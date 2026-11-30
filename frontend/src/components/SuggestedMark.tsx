import { Star } from 'lucide-react'
import { TEXTS } from '../texts.ts'

const S = TEXTS.scenes

// Marca la foto consigliata della scena (provvisoriamente la più nitida).
export default function SuggestedMark() {
  return (
    <span
      className="absolute bottom-1.5 left-1.5 flex items-center gap-1 rounded bg-bluebg px-1.5 py-0.5 text-[10px] font-bold text-bluet"
      title={S.suggestedTip}
    >
      <Star size={10} /> {S.suggested}
    </span>
  )
}
