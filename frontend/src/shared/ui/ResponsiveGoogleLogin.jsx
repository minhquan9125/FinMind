import { useEffect, useRef, useState } from "react";
import { GoogleLogin } from "@react-oauth/google";

export default function ResponsiveGoogleLogin(props) {
  const host = useRef(null);
  const [width, setWidth] = useState(null);
  useEffect(() => {
    const element = host.current;
    if (!element) return undefined;
    const update = () => {
      const measured = Math.floor(element.getBoundingClientRect().width || element.clientWidth || 320);
      setWidth(Math.max(200, Math.min(400, measured)));
    };
    const observer = new ResizeObserver(update);
    observer.observe(element);
    update();
    return () => observer.disconnect();
  }, []);
  return (
    <div ref={host} style={{ width: "100%", minWidth: 0, display: "flex", justifyContent: "center" }}>
      {width ? <GoogleLogin key={width} {...props} width={String(width)} /> : <div style={{ height: 40 }} />}
    </div>
  );
}
