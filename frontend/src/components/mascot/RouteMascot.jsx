import { useLocation } from "react-router-dom";
import MascotWidget from "./MascotWidget.jsx";

export default function RouteMascot() {
  const { pathname } = useLocation();
  return /^\/(?:admin|research)(?:\/|$)/i.test(pathname) ? null : <MascotWidget />;
}
