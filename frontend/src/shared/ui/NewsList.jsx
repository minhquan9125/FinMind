import AppIcon from "./AppIcon.jsx";

function inferPublisher(article) {
  if (article?.source) {
    const lower = String(article.source).trim().toLowerCase();
    if (lower === "cafef") return "CafeF";
    if (lower === "fireant") return "FireAnt";
    return article.source;
  }
  const url = String(article?.url || "").toLowerCase();
  if (url.includes("cafef.vn")) return "CafeF";
  return "FireAnt";
}

export default function NewsList({ articles = [], descriptions = false }) {
  return (
    <div className="approved-news-list">
      {articles.map((article, index) => {
        const url = /^https?:\/\//i.test(article.url || "")
          ? article.url
          : null;
        const title = url ? (
          <a href={url} target="_blank" rel="noopener noreferrer">
            {article.title}
          </a>
        ) : (
          article.title
        );
        const thumb = /^(\/images\/|https?:\/\/)/i.test(article.image_url || "")
          ? article.image_url
          : null;
        return (
          <article
            key={article.id || `${article.title}-${index}`}
            className={`approved-article${thumb ? " approved-article--with-thumb" : ""}`}
          >
            {thumb && (
              <img
                className="approved-article-thumb"
                src={thumb}
                alt=""
                loading="lazy"
                onError={(e) => {
                  e.currentTarget.style.display = "none";
                }}
              />
            )}
            <div className="approved-article-body">
              <div className="approved-article-category">
                {article.category || "Thị trường & doanh nghiệp"}
              </div>
              <h3>{title}</h3>
              {descriptions && article.description && (
                <p className="approved-article-description">
                  {article.description}
                </p>
              )}
              <p>
                {inferPublisher(article)} ·{" "}
                {article.published_at
                  ? new Date(article.published_at).toLocaleString("vi-VN")
                  : "Chưa rõ ngày công bố"}
                {article.marker === "check" && <> · Có bài tương đồng</>}
                {url && (
                  <a
                    className="approved-news-source"
                    href={url}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={`Mở bài gốc: ${article.title}`}
                  >
                    <AppIcon name="external" />
                  </a>
                )}
              </p>
            </div>
          </article>
        );
      })}
    </div>
  );
}
