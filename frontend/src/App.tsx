import { BrowserRouter, NavLink, Route, Routes } from 'react-router-dom';
import { Clapperboard, Download, Film, ImagePlus, Rocket, Scissors } from 'lucide-react';
import { ExportLibrary } from './pages/ExportLibrary';
import { MomentFinder } from './pages/MomentFinder';
import { ReferenceTracer } from './pages/ReferenceTracer';
import { ReviewStudio } from './pages/ReviewStudio';
import { SearchLauncher } from './pages/SearchLauncher';

const NAV_ITEMS = [
  { to: '/', label: 'Launcher', testId: 'nav-launcher', icon: Rocket },
  { to: '/review', label: 'Review Studio', testId: 'nav-review', icon: Film },
  { to: '/reference', label: 'Reference Tracer', testId: 'nav-reference', icon: ImagePlus },
  { to: '/exports', label: 'Export Library', testId: 'nav-exports', icon: Download },
  { to: '/moments', label: 'Moment Finder', testId: 'nav-moments', icon: Scissors },
];

export function App() {
  return (
    <BrowserRouter>
      <div className="min-h-screen bg-vault-bg text-slate-100">
        <header className="sticky top-0 z-30 border-b border-vault-border bg-vault-panel/95 backdrop-blur">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-3 sm:px-6">
            <div className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-cyan-600/20 text-cyan-400">
                <Clapperboard className="h-5 w-5" />
              </div>
              <div>
                <div className="text-sm font-bold tracking-tight text-white">ClipVault Local</div>
                <div className="text-[11px] text-slate-400">Copyright-Safe Footage Studio</div>
              </div>
            </div>

            <nav className="flex flex-wrap items-center gap-1.5">
              {NAV_ITEMS.map(({ to, label, testId, icon: Icon }) => (
                <NavLink
                  key={to}
                  to={to}
                  end={to === '/'}
                  data-testid={testId}
                  className={({ isActive }) =>
                    `inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                      isActive
                        ? 'bg-cyan-600 text-white'
                        : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                    }`
                  }
                >
                  <Icon className="h-3.5 w-3.5" />
                  {label}
                </NavLink>
              ))}
            </nav>
          </div>
        </header>

        <main className="mx-auto max-w-7xl px-4 py-6 sm:px-6">
          <Routes>
            <Route path="/" element={<SearchLauncher />} />
            <Route path="/review" element={<ReviewStudio />} />
            <Route path="/reference" element={<ReferenceTracer />} />
            <Route path="/exports" element={<ExportLibrary />} />
            <Route path="/moments" element={<MomentFinder />} />
          </Routes>
        </main>
      </div>
    </BrowserRouter>
  );
}

export default App;
