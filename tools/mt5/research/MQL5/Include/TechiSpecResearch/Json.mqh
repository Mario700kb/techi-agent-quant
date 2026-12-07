// TECHI Agent Quant: H8 native research interpreter (techi-spec-interpreter/1).
// Strict JSON reader for the canonical techi-strategy specification (sorted keys, no whitespace is required but
// whitespace is accepted). Closed grammar: RFC 8259 values only, no comments, no trailing commas, duplicate keys
// refused, depth <= 32, at most TSR_JSON_MAX_NODES nodes. Nodes live in parallel global arrays (MQL5 has no
// pointers): kind, key, number, string, first child, next sibling, child count, integer flag.
// Numbers are converted with StringToDouble (RFC 8259 grammar checked first); the Python side writes repr floats.
#ifndef TECHI_SPEC_RESEARCH_JSON_MQH
#define TECHI_SPEC_RESEARCH_JSON_MQH

#define TSR_J_NULL 0
#define TSR_J_FALSE 1
#define TSR_J_TRUE 2
#define TSR_J_NUMBER 3
#define TSR_J_STRING 4
#define TSR_J_ARRAY 5
#define TSR_J_OBJECT 6
#define TSR_JSON_MAX_NODES 8192
#define TSR_JSON_MAX_DEPTH 32

uchar g_tsr_jb[];          // the UTF-8 input
int g_tsr_jlen = 0;
int g_tsr_jpos = 0;
string g_tsr_jerr = "";
int g_tsr_jn = 0;          // nodes used
int g_tsr_jkind[];
string g_tsr_jkey[];
double g_tsr_jnum[];
string g_tsr_jstr[];
int g_tsr_jfirst[];
int g_tsr_jnext[];
int g_tsr_jcount[];
bool g_tsr_jint[];

bool TsrJsonFail(const string code)
  {
   if(g_tsr_jerr == "") g_tsr_jerr = code + "@" + IntegerToString(g_tsr_jpos);
   return false;
  }

int TsrJsonNew(const int kind)
  {
   if(g_tsr_jn >= TSR_JSON_MAX_NODES) return -1;
   const int n = g_tsr_jn;
   g_tsr_jn++;
   g_tsr_jkind[n] = kind;
   g_tsr_jkey[n] = "";
   g_tsr_jnum[n] = 0.0;
   g_tsr_jstr[n] = "";
   g_tsr_jfirst[n] = -1;
   g_tsr_jnext[n] = -1;
   g_tsr_jcount[n] = 0;
   g_tsr_jint[n] = false;
   return n;
  }

void TsrJsonSkipWs()
  {
   while(g_tsr_jpos < g_tsr_jlen)
     {
      const uchar c = g_tsr_jb[g_tsr_jpos];
      if(c != ' ' && c != '\t' && c != '\n' && c != '\r') return;
      g_tsr_jpos++;
     }
  }

bool TsrJsonLiteral(const string word)
  {
   const int n = StringLen(word);
   if(g_tsr_jpos + n > g_tsr_jlen) return false;
   for(int i = 0; i < n; i++)
      if(g_tsr_jb[g_tsr_jpos + i] != (uchar)StringGetCharacter(word, i)) return false;
   g_tsr_jpos += n;
   return true;
  }

int TsrHexValue(const uchar c)
  {
   if(c >= '0' && c <= '9') return c - '0';
   if(c >= 'a' && c <= 'f') return c - 'a' + 10;
   if(c >= 'A' && c <= 'F') return c - 'A' + 10;
   return -1;
  }

// A JSON string at g_tsr_jpos (the opening quote) into out; UTF-8 runs are decoded with CP_UTF8.
bool TsrJsonString(string &out)
  {
   out = "";
   if(g_tsr_jpos >= g_tsr_jlen || g_tsr_jb[g_tsr_jpos] != '"') return TsrJsonFail("string_expected");
   g_tsr_jpos++;
   int run = g_tsr_jpos;
   while(g_tsr_jpos < g_tsr_jlen)
     {
      const uchar c = g_tsr_jb[g_tsr_jpos];
      if(c < 0x20) return TsrJsonFail("string_control");
      if(c == '"' || c == '\\')
        {
         if(g_tsr_jpos > run) out += CharArrayToString(g_tsr_jb, run, g_tsr_jpos - run, CP_UTF8);
         if(c == '"')
           {
            g_tsr_jpos++;
            return true;
           }
         if(g_tsr_jpos + 1 >= g_tsr_jlen) return TsrJsonFail("string_escape");
         const uchar e = g_tsr_jb[g_tsr_jpos + 1];
         g_tsr_jpos += 2;
         if(e == '"') out += "\"";
         else if(e == '\\') out += "\\";
         else if(e == '/') out += "/";
         else if(e == 'b') out += ShortToString((ushort)8);
         else if(e == 'f') out += ShortToString((ushort)12);
         else if(e == 'n') out += "\n";
         else if(e == 'r') out += "\r";
         else if(e == 't') out += "\t";
         else if(e == 'u')
           {
            if(g_tsr_jpos + 4 > g_tsr_jlen) return TsrJsonFail("string_unicode");
            int code = 0;
            for(int k = 0; k < 4; k++)
              {
               const int h = TsrHexValue(g_tsr_jb[g_tsr_jpos + k]);
               if(h < 0) return TsrJsonFail("string_unicode");
               code = code * 16 + h;
              }
            g_tsr_jpos += 4;
            out += ShortToString((ushort)code);
           }
         else return TsrJsonFail("string_escape");
         run = g_tsr_jpos;
         continue;
        }
      g_tsr_jpos++;
     }
   return TsrJsonFail("string_unterminated");
  }

bool TsrIsDigit(const uchar c)
  {
   return c >= '0' && c <= '9';
  }

// RFC 8259 number: -?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?
bool TsrJsonNumber(const int node)
  {
   const int start = g_tsr_jpos;
   bool integer = true;
   if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == '-') g_tsr_jpos++;
   if(g_tsr_jpos >= g_tsr_jlen || !TsrIsDigit(g_tsr_jb[g_tsr_jpos])) return TsrJsonFail("number");
   if(g_tsr_jb[g_tsr_jpos] == '0') g_tsr_jpos++;
   else while(g_tsr_jpos < g_tsr_jlen && TsrIsDigit(g_tsr_jb[g_tsr_jpos])) g_tsr_jpos++;
   if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == '.')
     {
      integer = false;
      g_tsr_jpos++;
      if(g_tsr_jpos >= g_tsr_jlen || !TsrIsDigit(g_tsr_jb[g_tsr_jpos])) return TsrJsonFail("number_fraction");
      while(g_tsr_jpos < g_tsr_jlen && TsrIsDigit(g_tsr_jb[g_tsr_jpos])) g_tsr_jpos++;
     }
   if(g_tsr_jpos < g_tsr_jlen && (g_tsr_jb[g_tsr_jpos] == 'e' || g_tsr_jb[g_tsr_jpos] == 'E'))
     {
      integer = false;
      g_tsr_jpos++;
      if(g_tsr_jpos < g_tsr_jlen && (g_tsr_jb[g_tsr_jpos] == '+' || g_tsr_jb[g_tsr_jpos] == '-')) g_tsr_jpos++;
      if(g_tsr_jpos >= g_tsr_jlen || !TsrIsDigit(g_tsr_jb[g_tsr_jpos])) return TsrJsonFail("number_exponent");
      while(g_tsr_jpos < g_tsr_jlen && TsrIsDigit(g_tsr_jb[g_tsr_jpos])) g_tsr_jpos++;
     }
   const string text = CharArrayToString(g_tsr_jb, start, g_tsr_jpos - start, CP_UTF8);
   g_tsr_jnum[node] = StringToDouble(text);
   g_tsr_jint[node] = integer;
   if(!MathIsValidNumber(g_tsr_jnum[node])) return TsrJsonFail("number_range");
   return true;
  }

int TsrJsonValue(const int depth);

void TsrJsonAppendChild(const int parent, const int child, int &last)
  {
   if(last < 0) g_tsr_jfirst[parent] = child;
   else g_tsr_jnext[last] = child;
   last = child;
   g_tsr_jcount[parent]++;
  }

int TsrJsonValue(const int depth)
  {
   if(depth > TSR_JSON_MAX_DEPTH) { TsrJsonFail("depth"); return -1; }
   TsrJsonSkipWs();
   if(g_tsr_jpos >= g_tsr_jlen) { TsrJsonFail("value_expected"); return -1; }
   const uchar c = g_tsr_jb[g_tsr_jpos];
   int node = -1;
   if(c == '{')
     {
      node = TsrJsonNew(TSR_J_OBJECT);
      if(node < 0) { TsrJsonFail("too_many_nodes"); return -1; }
      g_tsr_jpos++;
      TsrJsonSkipWs();
      int last = -1;
      if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == '}') { g_tsr_jpos++; return node; }
      while(true)
        {
         TsrJsonSkipWs();
         string key = "";
         if(!TsrJsonString(key)) return -1;
         for(int k = g_tsr_jfirst[node]; k >= 0; k = g_tsr_jnext[k])
            if(g_tsr_jkey[k] == key) { TsrJsonFail("duplicate_key"); return -1; }
         TsrJsonSkipWs();
         if(g_tsr_jpos >= g_tsr_jlen || g_tsr_jb[g_tsr_jpos] != ':') { TsrJsonFail("colon_expected"); return -1; }
         g_tsr_jpos++;
         const int child = TsrJsonValue(depth + 1);
         if(child < 0) return -1;
         g_tsr_jkey[child] = key;
         TsrJsonAppendChild(node, child, last);
         TsrJsonSkipWs();
         if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == ',') { g_tsr_jpos++; continue; }
         if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == '}') { g_tsr_jpos++; return node; }
         TsrJsonFail("object_separator");
         return -1;
        }
     }
   if(c == '[')
     {
      node = TsrJsonNew(TSR_J_ARRAY);
      if(node < 0) { TsrJsonFail("too_many_nodes"); return -1; }
      g_tsr_jpos++;
      TsrJsonSkipWs();
      int last = -1;
      if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == ']') { g_tsr_jpos++; return node; }
      while(true)
        {
         const int child = TsrJsonValue(depth + 1);
         if(child < 0) return -1;
         TsrJsonAppendChild(node, child, last);
         TsrJsonSkipWs();
         if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == ',') { g_tsr_jpos++; continue; }
         if(g_tsr_jpos < g_tsr_jlen && g_tsr_jb[g_tsr_jpos] == ']') { g_tsr_jpos++; return node; }
         TsrJsonFail("array_separator");
         return -1;
        }
     }
   if(c == '"')
     {
      node = TsrJsonNew(TSR_J_STRING);
      if(node < 0) { TsrJsonFail("too_many_nodes"); return -1; }
      string text = "";
      if(!TsrJsonString(text)) return -1;
      g_tsr_jstr[node] = text;
      return node;
     }
   if(c == 't' || c == 'f' || c == 'n')
     {
      int kind = TSR_J_NULL;
      if(TsrJsonLiteral("true")) kind = TSR_J_TRUE;
      else if(TsrJsonLiteral("false")) kind = TSR_J_FALSE;
      else if(TsrJsonLiteral("null")) kind = TSR_J_NULL;
      else { TsrJsonFail("literal"); return -1; }
      node = TsrJsonNew(kind);
      if(node < 0) TsrJsonFail("too_many_nodes");
      return node;
     }
   node = TsrJsonNew(TSR_J_NUMBER);
   if(node < 0) { TsrJsonFail("too_many_nodes"); return -1; }
   if(!TsrJsonNumber(node)) return -1;
   return node;
  }

// Parses g_tsr_jb[0..len); returns the root node or -1 (g_tsr_jerr names the failure).
int TsrJsonParse(const int len)
  {
   g_tsr_jlen = len;
   g_tsr_jpos = 0;
   g_tsr_jerr = "";
   g_tsr_jn = 0;
   if(ArrayResize(g_tsr_jkind, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jkey, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jnum, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jstr, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jfirst, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jnext, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jcount, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES ||
      ArrayResize(g_tsr_jint, TSR_JSON_MAX_NODES) != TSR_JSON_MAX_NODES)
     {
      TsrJsonFail("memory");
      return -1;
     }
   const int root = TsrJsonValue(0);
   if(root < 0) return -1;
   TsrJsonSkipWs();
   if(g_tsr_jpos != g_tsr_jlen) { TsrJsonFail("trailing_data"); return -1; }
   return root;
  }

int TsrJsonKind(const int node)
  {
   if(node < 0 || node >= g_tsr_jn) return -1;
   return g_tsr_jkind[node];
  }

// The child of object `obj` named `key`, or -1.
int TsrJsonGet(const int obj, const string key)
  {
   if(TsrJsonKind(obj) != TSR_J_OBJECT) return -1;
   for(int c = g_tsr_jfirst[obj]; c >= 0; c = g_tsr_jnext[c])
      if(g_tsr_jkey[c] == key) return c;
   return -1;
  }

// Every key of object `obj` is in the comma-separated list `allowed`; the first other key is returned in `bad`.
bool TsrJsonOnlyKeys(const int obj, const string allowed, string &bad)
  {
   bad = "";
   if(TsrJsonKind(obj) != TSR_J_OBJECT) { bad = "not_an_object"; return false; }
   const string list = "," + allowed + ",";
   for(int c = g_tsr_jfirst[obj]; c >= 0; c = g_tsr_jnext[c])
     {
      const string key = g_tsr_jkey[c];
      if(StringFind(key, ",") >= 0 || StringFind(list, "," + key + ",") < 0) { bad = key; return false; }
     }
   return true;
  }

bool TsrJsonAbsentOrNull(const int obj, const string key)
  {
   const int n = TsrJsonGet(obj, key);
   return n < 0 || g_tsr_jkind[n] == TSR_J_NULL;
  }

bool TsrJsonStr(const int obj, const string key, string &out)
  {
   out = "";
   const int n = TsrJsonGet(obj, key);
   if(TsrJsonKind(n) != TSR_J_STRING) return false;
   out = g_tsr_jstr[n];
   return true;
  }

bool TsrJsonNum(const int obj, const string key, double &out)
  {
   out = 0.0;
   const int n = TsrJsonGet(obj, key);
   if(TsrJsonKind(n) != TSR_J_NUMBER) return false;
   out = g_tsr_jnum[n];
   return true;
  }

bool TsrJsonInt(const int obj, const string key, long &out)
  {
   out = 0;
   const int n = TsrJsonGet(obj, key);
   if(TsrJsonKind(n) != TSR_J_NUMBER || !g_tsr_jint[n]) return false;
   out = (long)g_tsr_jnum[n];
   return true;
  }

bool TsrJsonBool(const int obj, const string key, bool &out)
  {
   out = false;
   const int n = TsrJsonGet(obj, key);
   if(TsrJsonKind(n) == TSR_J_TRUE) { out = true; return true; }
   return TsrJsonKind(n) == TSR_J_FALSE;
  }

#endif
