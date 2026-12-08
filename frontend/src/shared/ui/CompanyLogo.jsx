import { useState } from "react";
import { graphCompanyLogo } from "../../pages/graph/graphImages.js";

export default function CompanyLogo({
  ticker,
  name,
  logoUrl,
  size = "md",
  className = "",
}) {
  const [failed, setFailed] = useState(false);
  const resolved = !failed
    ? logoUrl || graphCompanyLogo({ ticker, label: name })
    : null;

  return (
    <span
      className={`fm-company-logo fm-company-logo--${size}${resolved ? " has-image" : ""}${className ? ` ${className}` : ""}`}
      aria-hidden="true"
    >
      {resolved ? (
        <img
          src={resolved}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
        />
      ) : (
        ticker || "—"
      )}
    </span>
  );
}
