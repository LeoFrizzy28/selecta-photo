import type { ReactNode } from 'react'
import { Navigate, useParams } from 'react-router-dom'
import { useSessionKnown } from './useSessionKnown.ts'

// Pagine di una sessione (Export, Summary, Statistics): se la sessione non esiste più si torna a
// «New Session» (vedi useSessionKnown).
export default function SessionGate({ children }: { children: ReactNode }) {
  const id = Number(useParams().id)
  const known = useSessionKnown(id)
  if (known === 'gone') return <Navigate to="/" replace />
  if (known === 'checking') return null
  return children
}
