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
