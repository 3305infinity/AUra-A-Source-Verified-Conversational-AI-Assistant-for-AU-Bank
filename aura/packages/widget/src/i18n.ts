/**
 * Widget copy in English, Hindi and Hinglish.
 *
 * Deliberately a separate table from `apps/web/src/lib/i18n.ts` rather than a
 * shared package. The two have almost no strings in common — the web app has
 * a sidebar, an admin dashboard and a document uploader, none of which exist
 * here — and sharing would drag the web app's dependency tree into a bundle
 * that is supposed to stay small enough to drop onto someone else's page.
 *
 * What is *not* here: anything the server says. Answers, abstentions, refusals
 * and conflict explanations all arrive already localised, because the server
 * is the only place that knows which language it decided to answer in. The
 * widget translating them would be a second opinion about what the bank said.
 */

import type { AuraLanguage } from './types';

export type StringKey =
  | 'launcher'
  | 'launcherOpen'
  | 'panelLabel'
  | 'assistantName'
  | 'welcome'
  | 'inputLabel'
  | 'inputPlaceholder'
  | 'send'
  | 'sending'
  | 'thinking'
  | 'thinkingSlow'
  | 'close'
  | 'suggestionsLabel'
  | 'sources'
  | 'sourceOpens'
  | 'officialLinks'
  | 'conflictHeading'
  | 'limitationsHeading'
  | 'unansweredHeading'
  | 'helpful'
  | 'notHelpful'
  | 'feedbackThanks'
  | 'feedbackFailed'
  | 'retry'
  | 'errorOffline'
  | 'errorBlocked'
  | 'errorRateLimited'
  | 'errorServer'
  | 'errorUnknown'
  | 'errorConfig'
  | 'limitReached'
  | 'languageLabel'
  | 'newMessage'
  | 'effectiveFrom'
  | 'pageLabel'
  | 'titleUnavailable'
  | 'noAccountAccess';

type Table = Record<StringKey, string>;

const en: Table = {
  launcher: 'Ask AUra',
  launcherOpen: 'Close the assistant',
  panelLabel: 'AUra banking assistant',
  assistantName: 'AUra',
  welcome: 'Ask me about AU Bank products, fees, eligibility and rates.',
  inputLabel: 'Your question',
  inputPlaceholder: 'Ask a question…',
  send: 'Send',
  sending: 'Sending',
  thinking: 'Looking through the documents…',
  thinkingSlow: 'Still looking. The first question after a quiet spell takes longer while the search model loads.',
  close: 'Close',
  suggestionsLabel: 'Suggested questions',
  sources: 'Sources',
  sourceOpens: 'opens in a new tab',
  officialLinks: 'Official pages',
  conflictHeading: 'Sources disagree',
  limitationsHeading: 'Worth knowing',
  unansweredHeading: 'Not established',
  helpful: 'Helpful',
  notHelpful: 'Not helpful',
  feedbackThanks: 'Thank you — this is recorded for review.',
  feedbackFailed: 'Could not record that. Please try again.',
  retry: 'Try again',
  errorOffline: 'You appear to be offline. Check your connection and try again.',
  errorBlocked:
    'The assistant could not be reached. The page may be blocking the request.',
  errorRateLimited: 'Too many questions just now. Please wait a moment.',
  errorServer: 'The assistant is temporarily unavailable. Please try again shortly.',
  errorUnknown: 'Something went wrong. Please try again.',
  errorConfig: 'This assistant is not available on this page.',
  limitReached:
    'This conversation has reached its limit. Reload the page to start a new one.',
  languageLabel: 'Language',
  newMessage: 'New reply from AUra',
  effectiveFrom: 'Effective from',
  pageLabel: 'Page',
  titleUnavailable: 'Document title unavailable',
  noAccountAccess:
    'AUra cannot see your account or make transactions. Use AU Bank’s app, internet banking or a branch for anything account-specific.',
};

const hi: Table = {
  launcher: 'AUra से पूछें',
  launcherOpen: 'सहायक बंद करें',
  panelLabel: 'AUra बैंकिंग सहायक',
  assistantName: 'AUra',
  welcome: 'AU Bank के उत्पाद, शुल्क, पात्रता और ब्याज दरों के बारे में पूछें।',
  inputLabel: 'आपका प्रश्न',
  inputPlaceholder: 'अपना प्रश्न लिखें…',
  send: 'भेजें',
  sending: 'भेजा जा रहा है',
  thinking: 'दस्तावेज़ों में देखा जा रहा है…',
  thinkingSlow: 'अभी भी देखा जा रहा है। कुछ देर बाद का पहला प्रश्न अधिक समय लेता है, क्योंकि खोज मॉडल लोड होता है।',
  close: 'बंद करें',
  suggestionsLabel: 'सुझाए गए प्रश्न',
  sources: 'स्रोत',
  sourceOpens: 'नए टैब में खुलता है',
  officialLinks: 'आधिकारिक पृष्ठ',
  conflictHeading: 'स्रोतों में अंतर है',
  limitationsHeading: 'ध्यान देने योग्य',
  unansweredHeading: 'पुष्ट नहीं',
  helpful: 'उपयोगी',
  notHelpful: 'उपयोगी नहीं',
  feedbackThanks: 'धन्यवाद — इसे समीक्षा के लिए दर्ज कर लिया गया है।',
  feedbackFailed: 'दर्ज नहीं हो सका। कृपया फिर प्रयास करें।',
  retry: 'फिर प्रयास करें',
  errorOffline: 'आप ऑफ़लाइन लग रहे हैं। कनेक्शन जाँचकर फिर प्रयास करें।',
  errorBlocked: 'सहायक तक नहीं पहुँचा जा सका। यह पृष्ठ अनुरोध रोक रहा हो सकता है।',
  errorRateLimited: 'अभी बहुत प्रश्न आ गए हैं। कृपया थोड़ी प्रतीक्षा करें।',
  errorServer: 'सहायक फ़िलहाल उपलब्ध नहीं है। कृपया कुछ देर बाद प्रयास करें।',
  errorUnknown: 'कुछ गड़बड़ हुई। कृपया फिर प्रयास करें।',
  errorConfig: 'यह सहायक इस पृष्ठ पर उपलब्ध नहीं है।',
  limitReached:
    'यह बातचीत अपनी सीमा तक पहुँच गई है। नई शुरू करने के लिए पृष्ठ पुनः लोड करें।',
  languageLabel: 'भाषा',
  newMessage: 'AUra का नया उत्तर',
  effectiveFrom: 'प्रभावी तिथि',
  pageLabel: 'पृष्ठ',
  titleUnavailable: 'दस्तावेज़ का शीर्षक उपलब्ध नहीं',
  noAccountAccess:
    'AUra आपका खाता नहीं देख सकता और न ही कोई लेन-देन कर सकता है। खाते से जुड़ी किसी भी बात के लिए AU Bank के ऐप, इंटरनेट बैंकिंग या शाखा का उपयोग करें।',
};

const hiLatn: Table = {
  launcher: 'AUra se poochhein',
  launcherOpen: 'Assistant band karein',
  panelLabel: 'AUra banking assistant',
  assistantName: 'AUra',
  welcome: 'AU Bank ke products, charges, eligibility aur interest rates ke baare mein poochhein.',
  inputLabel: 'Aapka sawaal',
  inputPlaceholder: 'Apna sawaal likhein…',
  send: 'Bhejein',
  sending: 'Bheja ja raha hai',
  thinking: 'Documents mein dekha ja raha hai…',
  thinkingSlow: 'Abhi bhi dekha ja raha hai. Kuch der baad ka pehla sawaal zyada time leta hai, kyunki search model load hota hai.',
  close: 'Band karein',
  suggestionsLabel: 'Sujhaye gaye sawaal',
  sources: 'Sources',
  sourceOpens: 'naye tab mein khulta hai',
  officialLinks: 'Official pages',
  conflictHeading: 'Sources mein antar hai',
  limitationsHeading: 'Dhyaan dene yogya',
  unansweredHeading: 'Confirm nahi hua',
  helpful: 'Useful',
  notHelpful: 'Useful nahi',
  feedbackThanks: 'Dhanyavaad — review ke liye record kar liya gaya hai.',
  feedbackFailed: 'Record nahi ho saka. Kripya phir try karein.',
  retry: 'Phir try karein',
  errorOffline: 'Aap offline lag rahe hain. Connection check karke phir try karein.',
  errorBlocked: 'Assistant tak nahi pahuncha ja saka. Yeh page request rok raha ho sakta hai.',
  errorRateLimited: 'Abhi bahut sawaal aa gaye hain. Kripya thodi der rukein.',
  errorServer: 'Assistant filhaal available nahi hai. Kripya kuch der baad try karein.',
  errorUnknown: 'Kuch gadbad hui. Kripya phir try karein.',
  errorConfig: 'Yeh assistant is page par available nahi hai.',
  limitReached:
    'Yeh baatcheet apni limit tak pahunch gayi hai. Nayi shuru karne ke liye page reload karein.',
  languageLabel: 'Bhasha',
  newMessage: 'AUra ka naya jawaab',
  effectiveFrom: 'Effective from',
  pageLabel: 'Page',
  titleUnavailable: 'Document ka title uplabdh nahi',
  noAccountAccess:
    'AUra aapka account nahi dekh sakta aur na hi koi transaction kar sakta hai. Account se judi kisi bhi baat ke liye AU Bank ke app, internet banking ya branch ka upyog karein.',
};

const TABLES: Record<string, Table> = {
  en,
  hi,
  'hi-latn': hiLatn,
  // Tolerated on the way in only. `Language.HINGLISH` on the server is
  // `"hi-latn"` with a hyphen; an earlier comment here claimed an underscore,
  // and `ask()` trusted it and sent `hi_latn`, which the API rejects with a
  // 422. Every question asked in Hinglish failed. See `canonicalLanguage`.
  hi_latn: hiLatn,
};

/**
 * The spelling the API uses. One normalisation, in one place.
 *
 * Anything not recognised comes back as `en`, because a widget that cannot
 * name its language should ask in the one the server definitely accepts
 * rather than send a value that fails validation.
 */
export function canonicalLanguage(value: string | null | undefined): AuraLanguage {
  return knownLanguage(value) ?? 'en';
}

/**
 * The same normalisation, but `null` for a language the widget does not
 * support instead of a silent fall back to English.
 *
 * `setLanguage('ta')` must return `false`, not quietly switch the assistant
 * to English and report success. Anywhere a value is being *interpreted* --
 * a server config, a data attribute -- the fallback above is right; anywhere
 * a caller is being *answered*, this one is.
 */
export function knownLanguage(value: string | null | undefined): AuraLanguage | null {
  const lower = (value ?? '').toLowerCase().replace('_', '-');
  return lower === 'en' || lower === 'hi' || lower === 'hi-latn' ? lower : null;
}

/** Look up a string, falling back to English for an unknown language. */
export function t(language: string, key: StringKey): string {
  return (TABLES[language] ?? en)[key];
}

/** The BCP-47 tag for a `lang` attribute, which screen readers read. */
export function bcp47(language: string): string {
  if (language === 'hi') return 'hi';
  if (language === 'hi-latn' || language === 'hi_latn') return 'hi-Latn';
  return 'en';
}
