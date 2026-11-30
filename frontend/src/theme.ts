import { useCallback, useState } from 'react'

export type Theme = 'dark' | 'light'
const KEY = 'selecta-theme'

function apply(theme: Theme) {
  document.documentElement.classList.toggle('light', theme === 'light')
}

function initial(): Theme {
  let theme: Theme = 'dark'
  try {
    if (localStorage.getItem(KEY) === 'light') theme = 'light'
  } catch {
    // archiviazione non disponibile: resta il tema scuro
  }
  apply(theme)
  return theme
}

export function useTheme() {
  const [theme, setTheme] = useState<Theme>(initial)
  const toggle = useCallback(() => {
    const next: Theme = theme === 'dark' ? 'light' : 'dark'
    apply(next)
    setTheme(next)
    try {
      localStorage.setItem(KEY, next)
    } catch {
      // ignora
    }
  }, [theme])
  return { theme, toggle }
}
