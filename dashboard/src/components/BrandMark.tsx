/** The product mark: a candle chart inside an eye, in the accent orange (original artwork). */
export function BrandMark({ className = "size-12", glow = true }: { className?: string; glow?: boolean }) {
  return (
    <svg data-logo="techi" viewBox="0 0 48 48" className={`${className}${glow ? " drop-shadow-[0_0_14px_rgba(226,96,63,0.45)]" : ""}`} aria-hidden>
      <path d="M4 24c5-9 12-14 20-14s15 5 20 14c-5 9-12 14-20 14S9 33 4 24Z" fill="none" stroke="#e2603f" strokeWidth="2.4" strokeLinejoin="round" />
      <path d="M18 17v14M24 14v20M30 19v10" stroke="#e2603f" strokeWidth="1.6" strokeLinecap="round" />
      <rect x="15.6" y="20" width="4.8" height="7" rx="1" fill="#e2603f" />
      <rect x="21.6" y="18" width="4.8" height="10" rx="1" fill="#f08a6c" />
      <rect x="27.6" y="21" width="4.8" height="5" rx="1" fill="#e2603f" />
    </svg>
  );
}
