// The pages. Everything except /login needs a logged-in user.
//
//   /login            log in (admin or viewer)
//   /                 dashboard: crawls, queue, workers, errors; admins also start crawls and retry jobs
//   /search           keyword search with snippets and a site filter
//   /documents        browse documents (filters, pages)
//   /documents/:id    one document: cleaned content, source URL, version history
//   /ask              Phase 2: questions answered with citations, RAG / GraphRAG / both side by side
//   /graph            Phase 2: the knowledge graph around a node, with the quote of every edge

import { lazy, Suspense } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import { useAuth } from "./auth";
import Layout from "./components/Layout";
import Ask from "./pages/Ask";
import Dashboard from "./pages/Dashboard";
import DocumentPage from "./pages/DocumentPage";
import Documents from "./pages/Documents";
import Login from "./pages/Login";
import Search from "./pages/Search";

// Cytoscape.js is large: only the graph page loads it
const Graph = lazy(() => import("./pages/Graph"));

function RequireLogin({ children }: { children: JSX.Element }) {
  const { session } = useAuth();
  const location = useLocation();
  if (!session) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />;
  return children;
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route
        element={
          <RequireLogin>
            <Layout />
          </RequireLogin>
        }
      >
        <Route path="/" element={<Dashboard />} />
        <Route path="/search" element={<Search />} />
        <Route path="/documents" element={<Documents />} />
        <Route path="/documents/:id" element={<DocumentPage />} />
        <Route path="/ask" element={<Ask />} />
        <Route path="/graph" element={<Suspense fallback={<p className="muted">Loading...</p>}><Graph /></Suspense>} />
        <Route path="*" element={<p>Page not found.</p>} />
      </Route>
    </Routes>
  );
}
