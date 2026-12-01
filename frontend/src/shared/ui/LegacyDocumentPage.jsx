import { Link } from "../../app/router.jsx";
import UserShell from "./UserShell.jsx";

export default function LegacyDocumentPage({ title, description, links = [], children }) {
  return <UserShell className="fm-legacy">
    <main>
      <nav className="flex flex-wrap gap-4 text-sm text-blue-700" aria-label="Luồng tài liệu">
        <Link to="/dashboard">← Về tổng quan</Link>
        {links.map(([label, to]) => <Link key={to} to={to}>{label}</Link>)}
      </nav>
      <header className="my-6 space-y-2">
        <h1>{title}</h1>
        <p className="text-sm text-slate-600">{description}</p>
      </header>
      {children}
    </main>
  </UserShell>;
}
