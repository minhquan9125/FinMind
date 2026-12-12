import { Link, useAuth } from '../../app/router.jsx';
import { PATHS } from '../paths.js';
import FinMindMark from './FinMindMark.jsx';

export default function AuthFrame({ children }) {
  const { isAuthenticated, isSessionExpired } = useAuth();
  const signedIn = isAuthenticated && !isSessionExpired;
  return <div className="desk-auth-frame approved-auth-frame">
    <Link to={signedIn ? PATHS.dashboard : PATHS.home} className="approved-auth-brand" aria-label={signedIn ? "FinMind Tổng quan" : "FinMind trang chủ"}><FinMindMark />FinMind</Link>
    {children}
  </div>;
}
