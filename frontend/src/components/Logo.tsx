// Logo: una S spigolosa, inclinata a destra, tagliata a metà da una striscia dello sfondo
// con le due metà appena sfalsate.
export default function Logo({ size = 32 }: { size?: number }) {
  const s = 'M9 3 L27 3 L25 9 L14 9 L13.2 12.6 L24 12.6 L22.4 21.4 L11 21.4 L11.4 23.6 L22 23.6 L20.6 29 L3 29 L5 23 L16 23 L16.6 20 L6 20 L7.6 9.4 Z'
  return (
    <svg width={size} height={size} viewBox="0 0 32 32" aria-hidden="true">
      <defs>
        <clipPath id="logo-top">
          <rect x="0" y="0" width="32" height="15.4" />
        </clipPath>
        <clipPath id="logo-bottom">
          <rect x="0" y="16.6" width="32" height="16" />
        </clipPath>
      </defs>
      <g fill="var(--tw)">
        <path d={s} clipPath="url(#logo-top)" transform="translate(-0.8 0)" />
        <path d={s} clipPath="url(#logo-bottom)" transform="translate(0.8 0)" />
      </g>
    </svg>
  )
}
