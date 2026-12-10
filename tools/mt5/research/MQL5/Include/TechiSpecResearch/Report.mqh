// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// Output files in the tester agent sandbox, below MQL5\Files\techi_research\<run id>\ (the layout the existing
// collector Collect-TechiEvidence.ps1 reads): run.json, trades.csv, deals.csv, decisions.csv. Every file is
// rewritten whole by each finish call (OnTester, OnDeinit): no append state, no random name, no local clock.
#ifndef TECHI_SPEC_RESEARCH_REPORT_MQH
#define TECHI_SPEC_RESEARCH_REPORT_MQH
#include "Clock.mqh"

bool g_tsr_write_fault = false;

bool TsrWriteFile(const string path, const string text)
  {
   uchar bytes[];
   const int n = StringToCharArray(text, bytes, 0, WHOLE_ARRAY, CP_UTF8);  // includes the terminating zero
   const int handle = FileOpen(path, FILE_WRITE | FILE_BIN);
   if(handle == INVALID_HANDLE) { g_tsr_write_fault = true; return false; }
   uint written = 0;
   if(n > 1) written = FileWriteArray(handle, bytes, 0, n - 1);
   FileFlush(handle);
   FileClose(handle);
   const bool ok = n <= 1 || (int)written == n - 1;
   if(!ok) g_tsr_write_fault = true;
   return ok;
  }

// Reads a whole file of the sandbox (FILE_BIN); 0 ok, 1 missing, 2 too large, 3 read error.
int TsrReadFile(const string path, const int max_bytes, uchar &out[], int &n)
  {
   n = 0;
   if(!FileIsExist(path)) return 1;
   const int handle = FileOpen(path, FILE_READ | FILE_BIN | FILE_SHARE_READ);
   if(handle == INVALID_HANDLE) return 3;
   const ulong size = FileSize(handle);
   if(size > (ulong)max_bytes) { FileClose(handle); return 2; }
   const int want = (int)size;
   uint got = 0;
   if(ArrayResize(out, want > 0 ? want : 1) < 0) { FileClose(handle); return 3; }
   if(want > 0) got = FileReadArray(handle, out, 0, want);
   FileClose(handle);
   if((int)got != want) return 3;
   n = want;
   return 0;
  }

string TsrHex(const uchar &digest[], const int n)
  {
   const string digits = "0123456789abcdef";
   string out = "";
   for(int i = 0; i < n; i++)
      out += StringSubstr(digits, digest[i] >> 4, 1) + StringSubstr(digits, digest[i] & 15, 1);
   return out;
  }

// SHA-256 (lowercase hex) of data[0..n); "" on failure. CryptEncode refuses an empty array on native MT5, so the
// empty message is the FIPS 180-4 constant.
string TsrSha256(const uchar &data[], const int n)
  {
   if(n == 0) return "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
   uchar hash_input[];   // 'input' is a reserved MQL5 keyword (native MetaEditor 6380: errors 239 / 228 / 149)
   uchar key[];
   uchar result[];
   if(ArrayResize(hash_input, n) != n) return "";
   ArrayCopy(hash_input, data, 0, 0, n);
   if(CryptEncode(CRYPT_HASH_SHA256, hash_input, key, result) != 32) return "";
   return TsrHex(result, 32);
  }

bool TsrShaSelfTest()
  {
   uchar abc[3] = {'a', 'b', 'c'};
   return TsrSha256(abc, 3) == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad";
  }

string TsrNum(const double v, const int digits)
  {
   return DoubleToString(v, digits);
  }

string TsrMoney(const double v)
  {
   return DoubleToString(v, 2);
  }

// JSON string literal (escapes quote, backslash and control characters)
string TsrQ(const string text)
  {
   string out = "\"";
   const int n = StringLen(text);
   for(int i = 0; i < n; i++)
     {
      const ushort c = StringGetCharacter(text, i);
      if(c == '"') out += "\\\"";
      else if(c == '\\') out += "\\\\";
      else if(c == '\n') out += "\\n";
      else if(c == '\r') out += "\\r";
      else if(c == '\t') out += "\\t";
      else if(c < 32) out += "\\u00" + StringSubstr("0123456789abcdef", c >> 4, 1) + StringSubstr("0123456789abcdef", c & 15, 1);
      else out += ShortToString(c);
     }
   return out + "\"";
  }

string TsrQTime(const long utc)
  {
   return utc > 0 ? TsrQ(TsrIsoUtc(utc)) : "null";
  }

// CSV-safe text: separators, quotes and control characters become '_'
string TsrCsvSafe(const string text)
  {
   string out = "";
   const int n = StringLen(text);
   for(int i = 0; i < n; i++)
     {
      const ushort c = StringGetCharacter(text, i);
      if(c == ',' || c == '"' || c < 32) out += "_";
      else out += ShortToString(c);
     }
   return out;
  }

#endif
