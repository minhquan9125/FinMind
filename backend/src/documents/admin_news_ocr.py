"""News adapter for the existing annual-report PDF/Tesseract implementation."""
import hashlib
import importlib.util
import os
import shutil
import tempfile
import zipfile
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlparse

import requests

from .admin_ingestion import source_attachments, auto_review_reasons, is_trusted_media_url
from .job_recovery import job_worker


@lru_cache
def engine():
    path = Path(__file__).resolve().parents[3] / 'data_pipeline/annual_reports/OCR_annuals.py'
    spec = importlib.util.spec_from_file_location('finmind_existing_ocr', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def executable(name, variable):
    from ..core.config import get_settings
    configured = os.environ.get(variable) or getattr(get_settings(),variable.lower(),None)
    candidates = [configured, shutil.which(name)]
    if name == 'tesseract':
        candidates.append(r'C:\Program Files\Tesseract-OCR\tesseract.exe')
    else:
        candidates.extend((Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/native/poppler/Library/bin').glob('pdftoppm.exe'))
    return next((str(p) for p in candidates if p and Path(p).is_file()), None)


def checked_url(url):
    if not is_trusted_media_url(url):
        raise ValueError('OCR_SOURCE_HOST_NOT_ALLOWED')
    return url


class Images(HTMLParser):
    def __init__(self):
        super().__init__(); self.urls = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'img' and attrs.get('src'):
            self.urls.append(attrs['src'])


def sources(payload):
    result = list(source_attachments(payload))
    raw = payload.get('raw') or {}
    parser = Images()
    parser.feed(str(raw.get('content') or raw.get('originalContent') or ''))
    for url in parser.urls:
        result.append({'name': 'Ảnh trong bài', 'url': urljoin(payload['url'], url)})
    return list({item['url']: item for item in result}.values())


def download(url, target):
    for _ in range(5):
        checked_url(url)
        with requests.get(url, stream=True, timeout=(10, 60), allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers['Location']); continue
            response.raise_for_status()
            size = 0
            with target.open('wb') as stream:
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > 25 * 1024 * 1024: raise ValueError('OCR_FILE_EXCEEDS_25_MB')
                    stream.write(chunk)
            return
    raise ValueError('OCR_TOO_MANY_REDIRECTS')


_ZIP_MAGIC_PREFIXES = (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08')
MAX_OCR_FILES = 10
MAX_SINGLE_FILE_BYTES = 25 * 1024 * 1024
MAX_ZIP_TOTAL_BYTES = 50 * 1024 * 1024
MAX_ZIP_ENTRIES = 64


def _is_zip_path(path: Path) -> bool:
    with path.open('rb') as stream:
        return stream.read(4) in _ZIP_MAGIC_PREFIXES


def _should_ignore_zip_entry(raw_name: str) -> bool:
    norm = (raw_name or '').replace('\\', '/').strip('/')
    if not norm:
        return True
    parts = [part for part in norm.split('/') if part]
    if not parts or '__MACOSX' in parts:
        return True
    base = parts[-1]
    return base.startswith('._') or base.lower() in {'.ds_store', 'thumbs.db', 'desktop.ini'}


def _clean_member_name(raw_name: str, index: int) -> str:
    norm = (raw_name or '').replace('\\', '/').strip('/')
    base = PurePosixPath(norm).name
    cleaned = ''.join(ch for ch in base if ch >= ' ' and ch != '\x7f').strip()
    return cleaned or f'Tệp đính kèm {index}'


def _unpack_zip_members(path: Path, work: Path, *, max_files: int = MAX_OCR_FILES) -> list[dict]:
    work.mkdir(parents=True, exist_ok=True)
    try:
        zf = zipfile.ZipFile(path, 'r')
    except zipfile.BadZipFile as exc:
        raise ValueError('OCR_CORRUPT_ZIP_ARCHIVE') from exc
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError('OCR_ZIP_TOO_MANY_ENTRIES')
        if any(i.filename.replace('\\', '/').strip('/').lower() == '[content_types].xml' for i in infos):
            raise ValueError('OCR_OFFICE_DOCUMENT_NOT_SUPPORTED')
        members = []
        total_size = 0
        for info in infos:
            if info.is_dir():
                continue
            if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                raise ValueError('OCR_ZIP_UNSAFE_ENTRY')
            if _should_ignore_zip_entry(info.filename):
                continue
            if info.flag_bits & 0x1:
                raise ValueError('OCR_ZIP_ENCRYPTED_NOT_SUPPORTED')
            if len(members) + 1 > max_files:
                raise ValueError('OCR_EXCEEDS_10_FILES')
            member_index = len(members) + 1
            member_path = work / f'zip-member-{member_index}.bin'
            hasher = hashlib.sha256()
            member_size = 0
            try:
                with zf.open(info, 'r') as src, member_path.open('wb') as dst:
                    while True:
                        chunk = src.read(65536)
                        if not chunk:
                            break
                        member_size += len(chunk)
                        total_size += len(chunk)
                        if member_size > MAX_SINGLE_FILE_BYTES:
                            raise ValueError('OCR_FILE_EXCEEDS_25_MB')
                        if total_size > MAX_ZIP_TOTAL_BYTES:
                            raise ValueError('OCR_ZIP_EXCEEDS_50_MB')
                        hasher.update(chunk)
                        dst.write(chunk)
            except zipfile.BadZipFile as exc:
                raise ValueError('OCR_CORRUPT_ZIP_ARCHIVE') from exc
            except NotImplementedError as exc:
                raise ValueError('OCR_ZIP_UNSUPPORTED_COMPRESSION') from exc
            if member_size == 0:
                raise ValueError('OCR_EMPTY_DOCUMENT')
            if _is_zip_path(member_path):
                raise ValueError('OCR_NESTED_ARCHIVE_NOT_SUPPORTED')
            members.append({
                'name': _clean_member_name(info.filename, member_index),
                'path': member_path,
                'sha256': hasher.hexdigest(),
            })
        if not members:
            raise ValueError('OCR_ZIP_EMPTY')
        return members


def _extract_single_file(path, work):
    ocr = engine()
    with path.open('rb') as stream:
        pdf = stream.read(5) == b'%PDF-'
    if pdf:
        if ocr.count_pdf_pages(path) > 100: raise ValueError('OCR_PDF_EXCEEDS_100_PAGES')
        texts = ocr.extract_native_pages(path)
    else:
        from PIL import Image
        with Image.open(path) as image:
            image.verify()
        texts = ['']
    pages = []
    for number, text in enumerate(texts, 1):
        method = 'pdf_text'
        if not ocr.native_text_usable(text):
            tesseract = executable('tesseract', 'TESSERACT_CMD')
            poppler = executable('pdftoppm', 'PDFTOPPM_CMD')
            if not tesseract: raise ValueError('TESSERACT_NOT_AVAILABLE: cấu hình TESSERACT_CMD')
            if pdf and not poppler: raise ValueError('PDFTOPPM_NOT_AVAILABLE: cấu hình PDFTOPPM_CMD')
            local_data = Path(__file__).resolve().parents[3] / 'outputs/tools/tessdata'
            from ..core.config import get_settings
            configured_data = get_settings().tessdata_prefix
            if configured_data: os.environ.setdefault('TESSDATA_PREFIX',configured_data)
            if all((local_data / f'{language}.traineddata').is_file() for language in ('vie', 'eng')):
                os.environ.setdefault('TESSDATA_PREFIX', str(local_data))
            image = ocr.render_page(path, number, 350, poppler, work) if pdf else path
            image = ocr.preprocess_for_tesseract(image)
            text = ocr.run_tesseract(image, tesseract, 'vie+eng', 3)
            if not text.strip(): text = ocr.run_tesseract(image, tesseract, 'vie+eng', 6)
            method = 'tesseract'
        if not text.strip(): raise ValueError(f'OCR_EMPTY_PAGE_{number}')
        pages.append({'page_number': number, 'text': text.strip(), 'method': method})
    if not pages: raise ValueError('OCR_EMPTY_DOCUMENT')
    return pages


def extract_file(path, work):
    path = Path(path)
    work = Path(work)
    if _is_zip_path(path):
        members = _unpack_zip_members(path, work, max_files=MAX_OCR_FILES)
        combined = []
        for idx, member in enumerate(members, 1):
            member_work = work / f'member-work-{idx}'
            member_work.mkdir(parents=True, exist_ok=True)
            for page in _extract_single_file(member['path'], member_work):
                combined.append({**page, 'page_number': len(combined) + 1})
        if not combined:
            raise ValueError('OCR_EMPTY_DOCUMENT')
        return combined
    return _extract_single_file(path, work)


def extract_revision(queue, ident, aid, actor):
    record = queue.article(aid)
    if record['replacement_article_id']:
        child=queue.article(record['replacement_article_id'])
        return child['id'],len((child['payload'].get('extraction') or {}).get('files',[]))
    files = sources(record['payload'])
    if not files: raise ValueError('NO_PDF_OR_IMAGE_SOURCE')
    if len(files) > MAX_OCR_FILES: raise ValueError('OCR_EXCEEDS_10_FILES')
    results = []
    folder = queue.root / 'ocr' / ident / aid
    folder.mkdir(parents=True, exist_ok=True)
    for i, source in enumerate(files):
        queue.update_job(ident, 'RUNNING', current_article_id=aid,
                         current_file=i + 1, total_files=len(files))
        path = folder / f'source-{i + 1}.bin'
        download(source['url'], path)
        with tempfile.TemporaryDirectory(dir=folder) as work:
            work_path = Path(work)
            if _is_zip_path(path):
                remaining = MAX_OCR_FILES - len(results)
                if remaining <= 0:
                    raise ValueError('OCR_EXCEEDS_10_FILES')
                members = _unpack_zip_members(path, work_path, max_files=remaining)
                archive_sha = hashlib.sha256(path.read_bytes()).hexdigest()
                for idx, member in enumerate(members, 1):
                    member_work = work_path / f'member-work-{idx}'
                    member_work.mkdir(parents=True, exist_ok=True)
                    pages = extract_file(member['path'], member_work)
                    results.append({
                        **source,
                        'name': member['name'],
                        'archive_name': source['name'],
                        'archive_sha256': archive_sha,
                        'sha256': member['sha256'],
                        'pages': pages,
                    })
            else:
                if len(results) + 1 > MAX_OCR_FILES:
                    raise ValueError('OCR_EXCEEDS_10_FILES')
                pages = extract_file(path, work_path)
                results.append({**source, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'pages': pages})
    payload = dict(record['payload'])
    payload['content'] = payload.get('content', '') + '\n\n' + '\n\n'.join(
        f"[{file['name']} — trang {page['page_number']}]\n{page['text']}"
        for file in results for page in file['pages'])
    payload['extraction'] = {'parent_article_id': aid, 'engine': 'annual_reports/OCR_annuals.py',
                             'requires_review': True, 'files': results}
    return queue.save_ocr_revision(ident, aid, payload, actor), len(results)


@job_worker
def ocr_job(queue, ident):
    try:
        job = queue.get_job(ident)
        queue.update_job(ident, 'RUNNING', phase='OCR')
        aid = job['details']['article_ids'][0]
        revision, count = extract_revision(queue, ident, aid, job['actor'])
        queue.update_job(ident, 'COMPLETED', phase='OCR', article_id=revision, completed=count, total=count)
    except Exception as exc:
        if queue.get_job(ident)['status'] != 'INTERRUPTED':
            from .job_errors import failure_fields
            queue.update_job(ident, 'FAILED', **failure_fields(exc, 'OCR', job_id=ident))


@job_worker
def recheck_job(queue, ident):
    """Recheck held sources, extracting missing image/PDF text before review."""
    job = queue.get_job(ident)
    ids = job['details']['article_ids']
    results, errors, approved = [], [], 0
    try:
        queue.update_job(ident, 'RUNNING', phase='OCR', completed=0, total=len(ids))
        for i, aid in enumerate(ids):
            queue.update_job(ident, 'RUNNING', current_article_id=aid)
            try:
                record = queue.article(aid)
                if record['status'] != 'QUARANTINED':
                    results.append({'source_article_id': aid, 'status': 'SKIPPED'})
                elif {'OCR_REQUIRED', 'ATTACHMENT_TEXT_REQUIRED'} & set(auto_review_reasons(record['payload'])):
                    revision, _ = extract_revision(queue, ident, aid, job['actor'])
                    results.append({'source_article_id': aid, 'article_id': revision, 'status': 'PENDING',
                                    'title': record['payload'].get('title')})
                else:
                    decision = queue.auto_review(job['actor'], {aid}, recheck_previous=True, include_current=True)
                    approved += decision['approved']
                    results.append({'source_article_id': aid, 'status': queue.article(aid)['status']})
            except Exception as exc:
                if queue.get_job(ident)['status'] == 'INTERRUPTED': return
                from .job_errors import describe_error, redact
                errors.append({'article_id': aid, 'error': redact(exc),
                               'error_detail': describe_error(exc, 'SOURCE_EXTRACTION')})
            queue.update_job(ident, 'RUNNING', completed=i + 1, results=results, errors=errors, approved=approved,
                             extracted=sum(r['status'] == 'PENDING' for r in results))
        queue.update_job(ident, 'PARTIAL' if errors else 'COMPLETED', phase='WAITING_REVIEW')
    except Exception as exc:
        if queue.get_job(ident)['status'] != 'INTERRUPTED':
            from .job_errors import failure_fields
            queue.update_job(ident, 'FAILED', **failure_fields(exc, 'OCR', job_id=ident))
