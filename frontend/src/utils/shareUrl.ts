const ZERO_WIDTH_RE = /[\u200b\u200c\u200d\u2060\ufeff]/g;
const URL_EXTRACT_ALL_RE = /https?:\/\/[^\s"'<>）】》。，、！？；：”’》〉」』]+/gi;
const LEADING_URL_PUNCT = "\"'“‘([<{（【《〈「『";
const TRAILING_URL_PUNCT = ".,;:!?)]}>）】》。，、！？；：\"'”’》〉」』";
const X_HOST_RE = /^(?:(?:[a-z0-9-]+\.)*(?:x|twitter|fxtwitter|fixupx|vxtwitter|twittpr)\.com|t\.co)$/i;
const WECHAT_HOST_RE = /^(?:[a-z0-9-]+\.)*mp\.weixin\.qq\.com$/i;
const GENERIC_SHARE_TITLES = new Set([
  "微信",
  "wechat",
  "weixin",
  "微信公众平台",
  "weixin official accounts platform",
  "x",
  "twitter",
]);

const BRACKET_PAIRS: Record<string, string> = {
  ")": "(",
  "]": "[",
  "}": "{",
};

function countChar(str: string, ch: string): number {
  let count = 0;
  for (let i = 0; i < str.length; i += 1) {
    if (str[i] === ch) count += 1;
  }
  return count;
}

export function cleanSharedUrl(raw: string): string {
  let cleaned = (raw || "").replace(ZERO_WIDTH_RE, "").trim();
  while (cleaned.length > 0 && LEADING_URL_PUNCT.includes(cleaned[0])) {
    cleaned = cleaned.slice(1).trim();
  }
  while (cleaned.length > 0) {
    const last = cleaned[cleaned.length - 1];
    const opener = BRACKET_PAIRS[last];
    if (opener) {
      if (countChar(cleaned, last) > countChar(cleaned, opener)) {
        cleaned = cleaned.slice(0, -1);
        continue;
      }
      break;
    }
    if (TRAILING_URL_PUNCT.includes(last)) {
      cleaned = cleaned.slice(0, -1);
      continue;
    }
    break;
  }
  return cleaned.replaceAll("&amp;", "&");
}

export function extractCleanUrl(raw: string): string {
  const normalized = (raw || "").replace(ZERO_WIDTH_RE, "").trim();
  const matches = normalized.match(URL_EXTRACT_ALL_RE);
  if (!matches || matches.length === 0) return "";
  const cleanedCandidates = matches.map((item) => cleanSharedUrl(item)).filter(Boolean);
  if (cleanedCandidates.length === 0) return "";
  const prioritized = cleanedCandidates.find((item) => isWeChatUrl(item) || isXUrl(item));
  return prioritized ?? cleanedCandidates[0] ?? "";
}

export function isXUrl(raw: string): boolean {
  try {
    return X_HOST_RE.test(new URL(raw).hostname);
  } catch {
    return false;
  }
}

export function isWeChatUrl(raw: string): boolean {
  try {
    return WECHAT_HOST_RE.test(new URL(raw).hostname);
  } catch {
    return false;
  }
}

export function isGenericShareTitle(raw: string): boolean {
  const cleaned = (raw || "").replace(ZERO_WIDTH_RE, "").trim().toLowerCase();
  return !cleaned || GENERIC_SHARE_TITLES.has(cleaned);
}
