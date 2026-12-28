// The icons of the approved design (Figma V3.1), drawn once: 20 px for areas and controls, 16 px inside buttons and tables.
import type { SVGProps } from "react";

const I20 = {
  grid: <><rect x="3" y="3" width="6" height="6" rx="1.5" /><rect x="11" y="3" width="6" height="6" rx="1.5" /><rect x="3" y="11" width="6" height="6" rx="1.5" /><rect x="11" y="11" width="6" height="6" rx="1.5" /></>,
  candle: <><path d="M5 3v14M15 3v14M10 5v11" /><rect x="3.5" y="6" width="3" height="6" rx="1" /><rect x="13.5" y="5" width="3" height="5" rx="1" /><rect x="8.5" y="8" width="3" height="5" rx="1" /></>,
  flask: <path d="M8 3h4M8.5 3v5L4 16a1 1 0 0 0 .9 1.5h10.2A1 1 0 0 0 16 16l-4.5-8V3" />,
  layers: <><path d="M10 3 3 6.5l7 3.5 7-3.5L10 3Z" /><path d="m3 10 7 3.5 7-3.5M3 13.5 10 17l7-3.5" /></>,
  cpu: <><rect x="5" y="5" width="10" height="10" rx="2" /><path d="M8 2v3M12 2v3M8 15v3M12 15v3M2 8h3M2 12h3M15 8h3M15 12h3" /></>,
  shield: <path d="M10 2.5 4 5v4.5c0 3.8 2.6 6.6 6 7.9 3.4-1.3 6-4.1 6-7.9V5l-6-2.5Z" />,
  pulse: <path d="M2 10h3.5L8 4l4 12 2.5-6H18" />,
  inbox: <><path d="M3 11h4l1 2h4l1-2h4" /><path d="M4.5 4h11L17 11v5H3v-5l1.5-7Z" /></>,
  gear: <><circle cx="10" cy="10" r="2.6" /><path d="M10 2.5v2.2M10 15.3v2.2M2.5 10h2.2M15.3 10h2.2M4.7 4.7l1.6 1.6M13.7 13.7l1.6 1.6M4.7 15.3l1.6-1.6M13.7 6.3l1.6-1.6" /></>,
  stop: <><path d="M7 2.5h6l4.5 4.5v6L13 17.5H7L2.5 13V7L7 2.5Z" /><path d="M7.5 10h5" /></>,
  pause: <><rect x="5" y="4" width="3" height="12" rx="1" /><rect x="12" y="4" width="3" height="12" rx="1" /></>,
};
const I16 = {
  pop: <path d="M9 3h4v4M13 3 7.5 8.5M11 9.5V13H3V5h3.5" />,
  lock: <><rect x="3" y="7" width="10" height="7" rx="1.5" /><path d="M5.5 7V5a2.5 2.5 0 0 1 5 0v2" /></>,
  back: <path d="M10 3 5 8l5 5" />,
  fs: <path d="M3 6V3h3M10 3h3v3M13 10v3h-3M6 13H3v-3" />,
  leave: <path d="M6 3v3H3M10 3v3h3M13 10h-3v3M3 10h3v3" />,
  chat: <path d="M3 3.5h10a1 1 0 0 1 1 1v6a1 1 0 0 1-1 1H8L4.5 14v-2.5H3a1 1 0 0 1-1-1v-6a1 1 0 0 1 1-1ZM5 6.3h6M5 8.7h4" />,
  bin: <path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.5 8.5h6l.5-8.5M7 7v3.5M9 7v3.5" />,
  close: <path d="m4 4 8 8M12 4l-8 8" />,
  past: <path d="M3 8a5 5 0 1 0 1.5-3.5M3 3v2.5h2.5M8 5.5V8l1.8 1.2" />,
  plus: <path d="M8 3v10M3 8h10" />,
  warn: <path d="M8 2.5 14.5 13.5h-13L8 2.5ZM8 6.5v3.2M8 11.6v.1" />,
  task: <path d="M3.5 2.5h9v11h-9zM6 6h4M6 8.5h4M6 11h2" />,
  retry: <path d="M3 8a5 5 0 1 0 1.5-3.5M3 3v2.5h2.5" />,
};
export type IconName = keyof typeof I20 | keyof typeof I16;

export function Icon({ name, size, ...rest }: { name: IconName; size?: number } & SVGProps<SVGSVGElement>) {
  const big = name in I20;
  const px = size ?? (big ? 20 : 16);
  return (
    <svg viewBox={big ? "0 0 20 20" : "0 0 16 16"} width={px} height={px} className="shrink-0" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden {...rest}>
      {big ? I20[name as keyof typeof I20] : I16[name as keyof typeof I16]}
    </svg>
  );
}
