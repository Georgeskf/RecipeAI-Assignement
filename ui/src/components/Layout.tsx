import { NavLink, Outlet } from "react-router-dom";
import { useAuth } from "../auth";

export default function Layout() {
  const { session, logout } = useAuth();
  return (
    <>
      <header className="topbar">
        <span className="brand">RecipeAI</span>
        <nav>
          <NavLink to="/" end>Dashboard</NavLink>
          <NavLink to="/search">Search</NavLink>
          <NavLink to="/documents">Documents</NavLink>
          <NavLink to="/ask">Ask</NavLink>
          <NavLink to="/graph">Graph</NavLink>
          {/* OpenAPI / Swagger page of the API (log in there with the Authorize button) */}
          <a href="/api/docs" target="_blank" rel="noopener noreferrer">API docs ↗</a>
        </nav>
        <span className="user">
          {session?.username} <span className={`badge role-${session?.role}`}>{session?.role}</span>
          <button className="link" onClick={logout}>Log out</button>
        </span>
      </header>
      <main>
        <Outlet />
      </main>
    </>
  );
}
