import { ExternalLink, KeyRound, Settings } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { useConfig } from '../components/ConfigContext.tsx'
import { formatDate } from '../format.ts'
import { TEXTS } from '../texts.ts'

const T = TEXTS.guide
// Stima per 1.000 foto: ~1.000 token in input e ~120 in output per anteprima (media della
// taratura di pricing.toml, Fase 9).
const PER_PHOTO_IN = 1000
const PER_PHOTO_OUT = 120

function price(v: number | null): string {
  return v === null ? T.unknownPrice : `$${v.toFixed(2)}`
}

// «Where do I find the key?»: come ottenere la chiave e prezzi dei modelli proposti.
export default function Guide() {
  const { catalog } = useConfig()
  const navigate = useNavigate()

  return (
    <div className="h-full overflow-y-auto px-6 py-8 lg:px-12">
      <div className="mx-auto flex w-full max-w-4xl flex-col gap-6">
        <div className="flex items-end justify-between gap-4 border-b border-bd pb-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-t1">{T.title}</h1>
            <p className="text-xs text-t3">{T.subtitle}</p>
          </div>
          <button type="button" className="btn btn-p" onClick={() => navigate('/settings')}>
            <Settings size={14} /> {T.openSettings}
          </button>
        </div>

        <section className="card">
          <div className="cardh">
            <KeyRound size={14} /> {T.rulesTitle}
          </div>
          <ul className="flex list-disc flex-col gap-1.5 pl-5 text-xs text-t2">
            {T.rules.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </section>

        <div className="grid gap-6 md:grid-cols-2">
          {T.providers.map((p) => (
            <section key={p.name} className="card flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-bold text-tw">{p.name}</span>
                <a
                  href={p.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 text-[10px] text-bluet hover:underline"
                >
                  {T.official} <ExternalLink size={10} />
                </a>
              </div>
              <ol className="flex list-decimal flex-col gap-1.5 pl-5 text-xs text-t2">
                {p.steps.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ol>
            </section>
          ))}
        </div>

        {catalog && (
          <section className="card overflow-x-auto">
            <div className="cardh">{T.pricesTitle}</div>
            <table className="w-full text-left text-xs">
              <thead className="text-[10px] uppercase tracking-widest text-t3">
                <tr>
                  <th className="py-2 pr-4">{T.colProvider}</th>
                  <th className="py-2 pr-4">{T.colModel}</th>
                  <th className="py-2 pr-4 text-right">{T.colInput}</th>
                  <th className="py-2 pr-4 text-right">{T.colOutput}</th>
                  <th className="py-2 text-right">{T.colPer1000}</th>
                </tr>
              </thead>
              <tbody>
                {catalog.providers.flatMap((p) =>
                  p.models.map((m) => (
                    <tr key={m.id} className="border-t border-bd">
                      <td className="py-2 pr-4 text-t3">{p.label}</td>
                      <td className="py-2 pr-4 font-bold text-t1">{m.label}</td>
                      <td className="py-2 pr-4 text-right">{price(m.input_price)}</td>
                      <td className="py-2 pr-4 text-right">{price(m.output_price)}</td>
                      <td className="py-2 text-right text-t2">
                        {m.input_price === null || m.output_price === null
                          ? T.unknownPrice
                          : price((m.input_price * PER_PHOTO_IN + m.output_price * PER_PHOTO_OUT) / 1000)}
                      </td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
            <p className="mt-3 text-[10px] text-t3">{T.pricesNote(formatDate(catalog.prices_as_of))}</p>
          </section>
        )}
      </div>
    </div>
  )
}
