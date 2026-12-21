// How the operator names the two MT5 terminals: by the end of the account behind each ("Terminal 361", "T361"). The number comes from the masked
// login the server reports; without one the terminal keeps its role as its name. Never a guess.
const ROLE: Record<string, string> = { primary: "Intraday", "ea-scalping": "Scalping" };
const digits = (login?: string | null) => /(\d{3})$/.exec(login ?? "")?.[1] ?? null;

export const shortName = (id: string, login?: string | null): string => (digits(login) ? `T${digits(login)}` : ROLE[id] ?? id);
/** "Terminal 361"; ``t`` translates the word, never the number. */
export const terminalTitle = (t: (s: string) => string, id: string, login?: string | null): string => `${t("Terminal")} ${digits(login) ?? t(ROLE[id] ?? id)}`;
/** "•••361": the account by its last three digits, as everywhere in the design. */
export const masked = (login?: string | null): string | null => (login ? `•••${digits(login) ?? login}` : null);
export const accountType = (type?: string | null): string | null => (type === "standard" ? "Standard" : type === "raw_spread" ? "Raw Spread" : null);
