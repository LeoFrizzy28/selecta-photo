import { BrowserRouter, Route, Routes } from 'react-router-dom'
import { ConfigProvider } from './components/ConfigContext.tsx'
import LauncherPrompt from './components/LauncherPrompt.tsx'
import ServerState from './components/ServerState.tsx'
import { SessionsProvider } from './components/SessionsContext.tsx'
import Sidebar from './components/Sidebar.tsx'
import Welcome from './components/Welcome.tsx'
import Guide from './pages/Guide.tsx'
import ExportPage from './pages/ExportPage.tsx'
import NewSession from './pages/NewSession.tsx'
import SessionPage from './pages/SessionPage.tsx'
import Settings from './pages/Settings.tsx'
import StatsPage from './pages/StatsPage.tsx'
import SummaryPage from './pages/SummaryPage.tsx'
import SessionGate from './components/SessionGate.tsx'
import { useTheme } from './theme.ts'

export default function App() {
  const { theme, toggle } = useTheme()
  return (
    <BrowserRouter>
      <ConfigProvider>
        <SessionsProvider>
          <div className="flex h-full">
            <Sidebar theme={theme} onToggleTheme={toggle} />
            <main className="min-w-0 flex-1">
              <Routes>
                <Route path="/" element={<NewSession />} />
                <Route path="/sessions/:id" element={<SessionPage />} />
                <Route path="/sessions/:id/export" element={<SessionGate><ExportPage /></SessionGate>} />
                <Route path="/sessions/:id/summary" element={<SessionGate><SummaryPage /></SessionGate>} />
                <Route path="/sessions/:id/stats" element={<SessionGate><StatsPage /></SessionGate>} />
                <Route path="/settings" element={<Settings />} />
                <Route path="/guide" element={<Guide />} />
                <Route path="*" element={<NewSession />} />
              </Routes>
            </main>
          </div>
          <Welcome />
          <LauncherPrompt />
          <ServerState />
        </SessionsProvider>
      </ConfigProvider>
    </BrowserRouter>
  )
}
