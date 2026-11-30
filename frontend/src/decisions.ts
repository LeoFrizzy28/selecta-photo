// Decisioni di revisione: stessa regola del server (`backend/selecta/decisions.py`).
// Senza correzione dell'utente, in ogni gruppo vale la scelta dell'AI (o, senza valutazione AI,
// la foto consigliata dall'analisi locale); la correzione dell'utente vince sempre.
// «Your pick» SOSTITUISCE la scelta dell'AI: se l'utente tiene una foto del gruppo, la scelta
// dell'AI resta tenuta solo se anche lei è confermata a mano.

import type { Group } from './api.ts'

export type UserChoice = 'keep' | 'reject'
export type UserChoices = ReadonlyMap<number, UserChoice>
export type Filter = 'all' | 'ai' | 'rejected' | 'notReviewed'

export function defaultPick(g: Group): number | null {
  return g.ai_pick ?? g.recommended_photo
}

// 'keep': foto tenuta; 'yourPick': tenuta dall'utente al posto della scelta dell'AI; 'drop': scartata.
export type PhotoState = 'keep' | 'yourPick' | 'drop'

export function photoState(g: Group, photoId: number, user: UserChoices): PhotoState {
  const choice = user.get(photoId)
  const pick = defaultPick(g)
  if (choice === 'keep') return photoId === pick ? 'keep' : 'yourPick'
  if (choice === 'reject') return 'drop'
  if (g.photo_ids.some((id) => user.get(id) === 'keep')) return 'drop' // sostituita da «Your pick»
  return photoId === pick ? 'keep' : 'drop'
}

export function isKept(g: Group, photoId: number, user: UserChoices): boolean {
  return photoState(g, photoId, user) !== 'drop'
}

export function isReviewed(g: Group, user: UserChoices): boolean {
  return g.photo_ids.some((id) => user.has(id))
}

export function keptIds(groups: readonly Group[], user: UserChoices): number[] {
  return groups.flatMap((g) => g.photo_ids.filter((id) => isKept(g, id, user)))
}

export function matchesFilter(g: Group, user: UserChoices, f: Filter): boolean {
  switch (f) {
    case 'all':
      return true
    case 'ai':
      return g.ai_pick !== null
    case 'rejected':
      return g.photo_ids.some((id) => user.get(id) === 'reject')
    case 'notReviewed':
      return !isReviewed(g, user)
  }
}
