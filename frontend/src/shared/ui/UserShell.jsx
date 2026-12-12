import { useNavigate } from "../../app/router.jsx";
import { useAuth } from "../context/AuthContext.jsx";
import { userMenu } from "../navigation.js";
import Sidebar from "./Sidebar.jsx";
const paths = { dashboard: '/dashboard', companies: '/companies', copilot: '/research', watchlist: '/watchlist', graph: '/graph' };
export default function UserShell({ children, activeId = '', className = '', contentClassName = '' }) {
  const navigate = useNavigate();
  const { userProfile, logout } = useAuth();
  return <div className={`fm-workspace fm-user-shell flex min-h-screen ${className}`}>
    <Sidebar groups={userMenu} activeId={activeId} onSelect={id => navigate(paths[id])}
      profile={userProfile}
      onProfile={() => navigate('/profile')} onLogout={async () => { await logout(); navigate('/login'); }} />
    <div className={`min-w-0 flex-1 ${contentClassName}`}>{children}</div>
  </div>;
}
