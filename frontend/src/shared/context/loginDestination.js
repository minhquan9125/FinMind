import { primaryRole } from './authRoles.js';
import { PATHS } from '../paths.js';

export function loginDestination(user, from) {
  const admin = primaryRole(user?.roles) === 'admin';
  const upperRoles = Array.isArray(user?.roles) ? user.roles.map((r) => String(r).toUpperCase()) : [];
  const isEvaluator = upperRoles.includes('EVALUATOR');
  const isDataEngineer = upperRoles.includes('DATA_ENGINEER');
  const hasResearcher = upperRoles.includes('RESEARCHER');
  const pathname = from?.pathname;
  const safe = typeof pathname === 'string' && pathname.startsWith('/') && !pathname.startsWith('//') && !/[\\?#]/.test(pathname);
  const adminPath = safe && (pathname === '/admin' || pathname.startsWith('/admin/'));
  if (admin) return adminPath ? pathname : PATHS.admin;
  const allowedSubAdminPath = safe && (
    (isEvaluator && pathname === '/admin/evaluation') ||
    (isDataEngineer && (
      pathname === '/admin/ingestion' ||
      pathname === '/admin/jobs' || pathname.startsWith('/admin/jobs/') ||
      pathname === '/admin/corpus' || pathname.startsWith('/admin/corpus/')
    ))
  );
  if (allowedSubAdminPath) {
    return pathname + (typeof from?.search === 'string' && from.search.startsWith('?') ? from.search : '');
  }
  if (safe && !adminPath && !['/', '/login', '/register', '/forgot-password', '/reset-password'].includes(pathname)) {
    return pathname + (typeof from.search === 'string' && from.search.startsWith('?') ? from.search : '');
  }
  if (!hasResearcher && isEvaluator) return '/admin/evaluation';
  if (!hasResearcher && isDataEngineer) return '/admin/ingestion';
  return PATHS.dashboard;
}
