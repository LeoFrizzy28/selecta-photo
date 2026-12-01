// Voce di Selecta nel menu delle applicazioni (solo Linux, launcher.py sul server).
// Logica senza React, provata in launcher.test.ts.
import type { LauncherAction, LauncherStatus } from './api.ts'
import { TEXTS } from './texts.ts'

export type LauncherChoice = 'add' | 'later'

// «Add to menu» scrive la voce; «No thanks» salva "declined" e l'avviso non ricompare.
export const ACTION_FOR: Record<LauncherChoice, LauncherAction> = { add: 'install', later: 'decline' }

type Send = (action: LauncherAction) => Promise<{ launcher: LauncherStatus }>

// L'avviso si mostra una sola volta per pagina, e solo se il server dice che è possibile
// (Linux, non Docker, eseguibile trovato) e la domanda non è ancora stata fatta.
export class LauncherOffer {
  #offered = false

  shouldShow(status: LauncherStatus | null | undefined): boolean {
    if (this.#offered || !status || !status.supported || status.state !== 'unasked') return false
    this.#offered = true
    return true
  }

  async answer(choice: LauncherChoice, send: Send): Promise<LauncherStatus> {
    return (await send(ACTION_FOR[choice])).launcher
  }
}

export const launcherOffer = new LauncherOffer()

// Messaggio per un errore della voce del menu: quello del tipo dichiarato dal server, se noto.
export function launcherErrorText(kind: string | null | undefined, fallback: string): string {
  return (kind != null && TEXTS.app.launcherErrors[kind]) || fallback
}

// Testo con `comandi` tra apici inversi: parti dispari = codice.
export function codeParts(text: string): { text: string; code: boolean }[] {
  return text
    .split('`')
    .map((part, i) => ({ text: part, code: i % 2 === 1 }))
    .filter((p) => p.text !== '')
}
