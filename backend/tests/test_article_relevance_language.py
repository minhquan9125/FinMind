from src.documents.article_relevance import relevant_articles

def test_named_counterparty_in_body_outweighs_generic_headline():
    refs=[{'title':'ABC hợp tác nghiên cứu hàng không','symbols':['ABC'],
           'content':'ABC cùng Skywise hợp tác ứng dụng AI trên tàu bay.','id':'wrong'},
          {'title':'ABC bắt tay đối tác Nhật Bản tại Quảng Ninh','symbols':['ABC'],
           'content':'ABC và SkyDrive hợp tác triển khai xe bay tại Quảng Ninh.','id':'right'}]
    assert [r['id'] for r in relevant_articles('bài ABC vs SkyDrive hợp tác xe bay nói gì?',refs)]==['right']
    assert [r['id'] for r in relevant_articles('mình thấy tin ABC với đối tác Nhật Bản làm xe bay tại Quảng Ninh, kể rõ hơn với',refs)]==['right']
    assert not relevant_articles('bài ABC mở nhà máy sản xuất pin ở Đà Nẵng',refs)

def test_same_topic_keeps_all_tied_sources_for_publication_order():
    refs=[{'title':'ABC xây nhà máy bán dẫn','content':'ABC xây nhà máy bán dẫn','symbols':['ABC'],'id':i} for i in [1,2]]
    assert len(relevant_articles('tóm tắt bài ABC xây nhà máy bán dẫn',refs))==2


def test_roundup_containing_a_topic_does_not_displace_its_article():
    body='ABC cùng đối tác Nhật phát triển xe bay tại Quảng Ninh.'
    refs=[{'title':'Tổng hợp đầu tư nhà máy ở Bắc Ninh','content':body,'symbols':['ABC'],'id':'roundup'},
          {'title':'ABC cùng đối tác Nhật đề xuất phương tiện bay ở Quảng Ninh','content':body,'symbols':['ABC'],'id':'article'}]
    assert [r['id'] for r in relevant_articles('mình thấy tin ABC với đối tác Nhật làm xe bay ở Quảng Ninh, kể rõ hơn với',refs)]==['article']
