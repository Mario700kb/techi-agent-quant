// The frozen scalping protocols by the sha256 the server reports (packages/maq-api/tests/test_scalping_continuity.py pins the same values). The API
// names only the protocol it offers; the one that is running is known by its hash. An unknown hash is unknown, never guessed.
const KNOWN: Record<string, number> = {
  aebd7f1079d1695481202965b34ca3b22a5a3066a21305eb76a82ef8e2255ac9: 1, "74fc018437b37c86b843798b2eb1f70bce0fcbf865bbe48ce62ce4cb3f7fcebe": 2,
  "19ddf5edf53dcf288f014bdf1f58b9a512544aaa1ccfb2b3da62c776ee528944": 3, "06ca8dd90e0aae144b87522919bca59eb36b12caef5250d8f8bdd789071eef98": 4,
  "351c29c2dfd5fead6fdc68c4005e9f26c3aec8ff541ed198272e60b824eebd0e": 5,
};
export const protocolNumber = (sha256: string | null | undefined): number | null => (sha256 ? KNOWN[sha256] ?? null : null);
