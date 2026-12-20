/**
 * Interface language.
 *
 * The three values match the backend `Language` enum exactly (`en`, `hi`,
 * `hi-latn`), because the selection is passed straight through as the
 * `language` field on `POST /api/v1/answers`.
 *
 * ## What selecting a language does and does not promise
 *
 * It translates **this interface**. Whether the *answer* comes back in that
 * language depends on the corpus and the configured provider: the shipped
 * `extractive` provider quotes source documents verbatim, so an English-only
 * corpus returns English text no matter what is selected. The UI therefore
 * never claims the answer is in the chosen language — it renders
 * `answer.language`, which is what the backend actually produced, and shows a
 * notice when the two differ. See `LanguageMismatchNotice`.
 */
import type { Language } from './api/types'

export const LANGUAGES: readonly { value: Language; label: string; english: string }[] = [
  { value: 'en', label: 'English', english: 'English' },
  { value: 'hi', label: 'हिंदी', english: 'Hindi' },
  { value: 'hi-latn', label: 'Hinglish', english: 'Hinglish' },
]

export interface Strings {
  appTagline: string
  newConversation: string
  recentConversations: string
  noConversations: string
  suggestedTopics: string
  composerPlaceholder: string
  send: string
  stop: string
  retry: string
  thinking: string
  welcomeTitle: string
  welcomeBody: string
  suggestedPrompts: string
  /** Heading shown when no authorised content has been indexed yet. */
  awaitingContentTitle: string
  /**
   * Shown when the corpus status call *failed*, which is not the same thing
   * as an empty corpus. Conflating the two told a user "nothing is indexed"
   * on a cold start, which was simply false.
   */
  statusUnavailableTitle: string
  statusUnavailableBody: string
  /**
   * Body for that state. It must not imply the assistant is broken — it is
   * working correctly and has nothing approved to read.
   */
  awaitingContentBody: string
  /** Caption above verified chips, naming where they came from. */
  examplesLabel: string
  examplesStart: string
  sourcesLabel: string
  viewSource: string
  you: string
  assistant: string
  sources: string
  viewSources: string
  hideSources: string
  /** Caption above derived follow-up question chips. */
  followUpsLabel: string
  /** Shown in the sources panel before any answer has cited anything. */
  sourcesEmptyHint: string
  closeSources: string
  /** Caption above the three guided-journey buttons. */
  journeysLabel: string
  /** Replaces a journey's hint when it needs indexed content and there is none. */
  journeyNeedsContent: string
  language: string
  settings: string
  profile: string
  signedOut: string
  collapseSidebar: string
  expandSidebar: string
  copy: string
  copied: string
  unavailable: string
  workflows: string
  /** Conversation history, now that it is an account record rather than a cache. */
  loadingConversations: string
  conversationsFailed: string
  showArchived: string
  hideArchived: string
  noArchivedConversations: string
  rename: string
  /** Archives every active thread. Not a delete -- see the sidebar comment. */
  archiveAll: string
  archive: string
  restore: string
  deleteForever: string
  save: string
  cancelEdit: string
  openingConversation: string
  conversationFailed: string
  archivedNotice: string
  /** Voice input. */
  voiceStart: string
  voiceStop: string
  voiceCancel: string
  voiceTranscribing: string
  voiceReview: string
  voiceDismiss: string
  signOut: string
  /**
   * Answer feedback.
   *
   * `feedbackCommentHint` is not decoration. The comment box sits directly
   * under a banking answer, which makes it the likeliest place in the product
   * for someone to type an OTP or a card number along with "this is wrong for
   * my account". The server refuses such a comment outright; saying so before
   * they type is kinder than refusing afterwards.
   */
  feedbackPrompt: string
  feedbackHelpful: string
  feedbackNotHelpful: string
  feedbackThanks: string
  feedbackReasonPrompt: string
  feedbackReasonIncorrect: string
  feedbackReasonMissing: string
  feedbackReasonIrrelevant: string
  feedbackReasonCitation: string
  feedbackReasonLanguage: string
  feedbackReasonOther: string
  feedbackCommentLabel: string
  feedbackCommentHint: string
  feedbackSubmit: string
  feedbackSubmitting: string
  feedbackWithdraw: string
  feedbackWithdrawn: string
  feedbackFailed: string
  feedbackNotTraining: string
}

const en: Strings = {
  appTagline: 'Banking information assistant',
  newConversation: 'New conversation',
  recentConversations: 'Recent',
  noConversations: 'No conversations yet.',
  suggestedTopics: 'Explore',
  composerPlaceholder: 'Ask about accounts, fees, rates, loans or documents…',
  send: 'Send',
  stop: 'Stop',
  retry: 'Try again',
  thinking: 'Searching the document corpus',
  welcomeTitle: 'What would you like to know?',
  welcomeBody:
    'AUra answers from published banking documents and cites the source for every claim. It has no access to individual accounts.',
  suggestedPrompts: 'Try one of these',
  awaitingContentTitle: 'Knowledge base awaiting authorised content',
  awaitingContentBody:
    'No approved source documents have been indexed yet, so AUra has nothing it is allowed to quote. Ask a question and it will tell you plainly that the evidence is missing rather than guess. An administrator can import approved documents from the admin dashboard.',
  statusUnavailableTitle: 'Could not check the knowledge base',
  statusUnavailableBody:
    'The corpus status request did not come back, so this screen cannot say what is indexed. It may simply be starting up. Ask a question — the answer itself is unaffected, and it will cite a source or tell you the evidence is missing.',
  examplesLabel: 'Try an example',
  examplesStart: 'Start this conversation',
  sourcesLabel: 'Sources',
  viewSource: 'View source',
  you: 'You',
  assistant: 'AUra',
  sources: 'Sources',
  viewSources: 'Show sources',
  hideSources: 'Hide sources',
  followUpsLabel: 'Ask next',
  sourcesEmptyHint:
    'Ask a question. Any document an answer relies on appears here, with its own link and dates.',
  closeSources: 'Close sources',
  journeysLabel: 'Start here',
  journeyNeedsContent: 'Needs indexed content — will say so if it finds none',
  language: 'Language',
  settings: 'Settings',
  profile: 'Profile',
  signedOut: 'Not signed in',
  collapseSidebar: 'Collapse sidebar',
  expandSidebar: 'Expand sidebar',
  copy: 'Copy',
  copied: 'Copied',
  unavailable: 'Unavailable',
  workflows: 'Tools',
  loadingConversations: 'Loading your conversations…',
  conversationsFailed: 'Could not load your conversations.',
  showArchived: 'Show archived',
  hideArchived: 'Show active',
  noArchivedConversations: 'Nothing archived.',
  rename: 'Rename',
  archiveAll: 'Archive all conversations',
  archive: 'Archive',
  restore: 'Restore',
  deleteForever: 'Delete permanently',
  save: 'Save',
  cancelEdit: 'Cancel',
  openingConversation: 'Opening conversation…',
  conversationFailed: 'Could not open this conversation.',
  archivedNotice: 'This conversation is archived. Restore it to carry on.',
  signOut: 'Sign out',
  feedbackPrompt: 'Was this answer helpful?',
  feedbackHelpful: 'Helpful',
  feedbackNotHelpful: 'Not helpful',
  feedbackThanks: 'Thanks — this was recorded.',
  feedbackReasonPrompt: 'What went wrong? (optional)',
  feedbackReasonIncorrect: 'The answer is incorrect',
  feedbackReasonMissing: 'Information is missing',
  feedbackReasonIrrelevant: 'The result is irrelevant',
  feedbackReasonCitation: 'The citation is wrong',
  feedbackReasonLanguage: 'Wrong language',
  feedbackReasonOther: 'Something else',
  feedbackCommentLabel: 'Anything to add? (optional)',
  feedbackCommentHint: 'Please do not include an OTP, card number, account number or password. Comments containing them are refused, not stored.',
  feedbackSubmit: 'Send feedback',
  feedbackSubmitting: 'Sending…',
  feedbackWithdraw: 'Withdraw',
  feedbackWithdrawn: 'Feedback withdrawn.',
  feedbackFailed: 'Feedback could not be saved.',
  feedbackNotTraining: 'Feedback is read by the team. It is never treated as banking information and never becomes training data on its own.',
  voiceStart: 'Record a spoken question',
  voiceStop: 'Stop recording and transcribe',
  voiceCancel: 'Discard',
  voiceTranscribing: 'Transcribing…',
  voiceReview: 'Check the transcription before sending. Edit it if anything was misheard.',
  voiceDismiss: 'Dismiss',
}

const hi: Strings = {
  appTagline: 'बैंकिंग जानकारी सहायक',
  newConversation: 'नई बातचीत',
  recentConversations: 'हाल की बातचीत',
  noConversations: 'अभी कोई बातचीत नहीं।',
  suggestedTopics: 'विषय',
  composerPlaceholder: 'खाते, शुल्क, दरें, ऋण या दस्तावेज़ों के बारे में पूछें…',
  send: 'भेजें',
  stop: 'रोकें',
  retry: 'फिर कोशिश करें',
  thinking: 'दस्तावेज़ों में खोजा जा रहा है',
  welcomeTitle: 'आप क्या जानना चाहेंगे?',
  welcomeBody:
    'AUra प्रकाशित बैंकिंग दस्तावेज़ों से उत्तर देता है और हर कथन का स्रोत बताता है। इसे किसी व्यक्तिगत खाते की जानकारी उपलब्ध नहीं है।',
  suggestedPrompts: 'इनमें से कोई आज़माएँ',
  awaitingContentTitle: 'ज्ञान-भंडार अधिकृत सामग्री की प्रतीक्षा में है',
  awaitingContentBody:
    'अभी तक कोई अनुमोदित स्रोत दस्तावेज़ अनुक्रमित नहीं हुआ है, इसलिए AUra के पास उद्धृत करने योग्य कुछ नहीं है। प्रश्न पूछने पर वह अनुमान लगाने के बजाय स्पष्ट रूप से बताएगा कि प्रमाण उपलब्ध नहीं है। प्रशासक एडमिन डैशबोर्ड से अनुमोदित दस्तावेज़ आयात कर सकते हैं।',
  statusUnavailableTitle: 'ज्ञान-भंडार की स्थिति जाँची नहीं जा सकी',
  statusUnavailableBody:
    'कॉर्पस स्थिति का अनुरोध वापस नहीं आया, इसलिए यह स्क्रीन नहीं बता सकती कि क्या अनुक्रमित है। संभव है कि सिस्टम अभी शुरू हो रहा हो। प्रश्न पूछें — उत्तर पर इसका कोई असर नहीं पड़ता; वह या तो स्रोत बताएगा या कहेगा कि प्रमाण उपलब्ध नहीं है।',
  examplesLabel: 'एक उदाहरण आज़माएँ',
  examplesStart: 'यह बातचीत शुरू करें',
  sourcesLabel: 'स्रोत',
  viewSource: 'स्रोत देखें',
  you: 'आप',
  assistant: 'AUra',
  sources: 'स्रोत',
  viewSources: 'स्रोत दिखाएँ',
  hideSources: 'स्रोत छिपाएँ',
  followUpsLabel: 'आगे पूछें',
  sourcesEmptyHint:
    'कोई प्रश्न पूछें। उत्तर जिन दस्तावेज़ों पर आधारित होगा, वे यहाँ अपने लिंक और तिथियों सहित दिखेंगे।',
  closeSources: 'स्रोत बंद करें',
  journeysLabel: 'यहाँ से शुरू करें',
  journeyNeedsContent: 'अनुक्रमित सामग्री आवश्यक — न मिलने पर बता देगा',
  language: 'भाषा',
  settings: 'सेटिंग्स',
  profile: 'प्रोफ़ाइल',
  signedOut: 'साइन इन नहीं हैं',
  collapseSidebar: 'साइडबार छोटा करें',
  expandSidebar: 'साइडबार बड़ा करें',
  copy: 'कॉपी करें',
  copied: 'कॉपी हो गया',
  unavailable: 'उपलब्ध नहीं',
  workflows: 'टूल्स',
  loadingConversations: 'आपकी बातचीत लोड हो रही है…',
  conversationsFailed: 'आपकी बातचीत लोड नहीं हो सकी।',
  showArchived: 'संग्रहीत दिखाएँ',
  hideArchived: 'सक्रिय दिखाएँ',
  noArchivedConversations: 'कुछ भी संग्रहीत नहीं।',
  rename: 'नाम बदलें',
  archiveAll: 'सभी बातचीत संग्रह करें',
  archive: 'संग्रह करें',
  restore: 'वापस लाएँ',
  deleteForever: 'स्थायी रूप से हटाएँ',
  save: 'सहेजें',
  cancelEdit: 'रद्द करें',
  openingConversation: 'बातचीत खोली जा रही है…',
  conversationFailed: 'यह बातचीत नहीं खुल सकी।',
  archivedNotice: 'यह बातचीत संग्रहीत है। जारी रखने के लिए इसे वापस लाएँ।',
  signOut: 'साइन आउट',
  feedbackPrompt: 'क्या यह उत्तर उपयोगी रहा?',
  feedbackHelpful: 'उपयोगी',
  feedbackNotHelpful: 'उपयोगी नहीं',
  feedbackThanks: 'धन्यवाद — यह दर्ज कर लिया गया है।',
  feedbackReasonPrompt: 'क्या गड़बड़ रही? (वैकल्पिक)',
  feedbackReasonIncorrect: 'उत्तर गलत है',
  feedbackReasonMissing: 'जानकारी अधूरी है',
  feedbackReasonIrrelevant: 'परिणाम असंगत है',
  feedbackReasonCitation: 'संदर्भ गलत है',
  feedbackReasonLanguage: 'गलत भाषा',
  feedbackReasonOther: 'कुछ और',
  feedbackCommentLabel: 'कुछ और कहना चाहेंगे? (वैकल्पिक)',
  feedbackCommentHint: 'कृपया OTP, कार्ड नंबर, खाता संख्या या पासवर्ड न लिखें। ऐसी टिप्पणियाँ अस्वीकार की जाती हैं, सहेजी नहीं जातीं।',
  feedbackSubmit: 'प्रतिक्रिया भेजें',
  feedbackSubmitting: 'भेजा जा रहा है…',
  feedbackWithdraw: 'वापस लें',
  feedbackWithdrawn: 'प्रतिक्रिया वापस ले ली गई।',
  feedbackFailed: 'प्रतिक्रिया सहेजी नहीं जा सकी।',
  feedbackNotTraining: 'प्रतिक्रिया टीम पढ़ती है। इसे बैंकिंग जानकारी नहीं माना जाता और यह स्वयं प्रशिक्षण डेटा नहीं बनती।',
  voiceStart: 'बोलकर प्रश्न रिकॉर्ड करें',
  voiceStop: 'रिकॉर्डिंग रोककर लिखें',
  voiceCancel: 'रद्द करें',
  voiceTranscribing: 'लिखा जा रहा है…',
  voiceReview: 'भेजने से पहले लिखा हुआ पाठ जाँच लें। कुछ ग़लत सुना गया हो तो उसे ठीक करें।',
  voiceDismiss: 'हटाएँ',
}

const hinglish: Strings = {
  appTagline: 'Banking information assistant',
  newConversation: 'Nayi baat-cheet',
  recentConversations: 'Recent',
  noConversations: 'Abhi koi conversation nahi hai.',
  suggestedTopics: 'Topics',
  composerPlaceholder: 'Account, fees, rates, loan ya documents ke baare mein poochhein…',
  send: 'Bhejein',
  stop: 'Rokein',
  retry: 'Dobara try karein',
  thinking: 'Documents mein search kar rahe hain',
  welcomeTitle: 'Aap kya jaanna chahenge?',
  welcomeBody:
    'AUra published banking documents se answer deta hai aur har claim ka source batata hai. Iske paas kisi individual account ki jankari nahi hai.',
  suggestedPrompts: 'Inme se koi try karein',
  awaitingContentTitle: 'Knowledge base authorised content ka intezaar kar raha hai',
  awaitingContentBody:
    'Abhi tak koi approved source document index nahi hua hai, isliye AUra ke paas quote karne ke liye kuch nahi hai. Question poochhne par wo guess karne ke bajaye saaf bata dega ki evidence nahi hai. Administrator admin dashboard se approved documents import kar sakte hain.',
  statusUnavailableTitle: 'Knowledge base ka status check nahi ho paaya',
  statusUnavailableBody:
    'Corpus status ka request wapas nahi aaya, isliye ye screen nahi bata sakti ki kya indexed hai. Ho sakta hai system abhi start ho raha ho. Question poochhein — answer par koi farq nahi padta; wo ya to source batayega ya kahega ki evidence nahi hai.',
  examplesLabel: 'Ek example try karein',
  examplesStart: 'Yeh baatcheet shuru karein',
  sourcesLabel: 'Sources',
  viewSource: 'Source dekhein',
  you: 'Aap',
  assistant: 'AUra',
  sources: 'Sources',
  viewSources: 'Sources dikhayein',
  hideSources: 'Sources chhupayein',
  followUpsLabel: 'Aage poochhein',
  sourcesEmptyHint:
    'Koi sawaal poochhein. Jin documents par answer based hoga, woh yahan apne link aur dates ke saath dikhenge.',
  closeSources: 'Sources band karein',
  journeysLabel: 'Yahan se shuru karein',
  journeyNeedsContent: 'Indexed content chahiye — na mile to bata dega',
  language: 'Bhasha',
  settings: 'Settings',
  profile: 'Profile',
  signedOut: 'Sign in nahi kiya hai',
  collapseSidebar: 'Sidebar chhota karein',
  expandSidebar: 'Sidebar bada karein',
  copy: 'Copy',
  copied: 'Copy ho gaya',
  unavailable: 'Uplabdh nahi',
  workflows: 'Tools',
  loadingConversations: 'Aapki conversations load ho rahi hain…',
  conversationsFailed: 'Aapki conversations load nahi ho sakin.',
  showArchived: 'Archived dikhayein',
  hideArchived: 'Active dikhayein',
  noArchivedConversations: 'Kuch bhi archived nahi hai.',
  rename: 'Naam badlein',
  archiveAll: 'Saari conversations archive karein',
  archive: 'Archive karein',
  restore: 'Wapas layein',
  deleteForever: 'Permanently delete karein',
  save: 'Save karein',
  cancelEdit: 'Cancel',
  openingConversation: 'Conversation khul rahi hai…',
  conversationFailed: 'Yeh conversation khul nahi saki.',
  archivedNotice: 'Yeh conversation archived hai. Jaari rakhne ke liye wapas layein.',
  signOut: 'Sign out',
  feedbackPrompt: 'Kya yeh answer useful raha?',
  feedbackHelpful: 'Useful',
  feedbackNotHelpful: 'Useful nahi',
  feedbackThanks: 'Shukriya — record kar liya gaya hai.',
  feedbackReasonPrompt: 'Kya galat tha? (optional)',
  feedbackReasonIncorrect: 'Answer galat hai',
  feedbackReasonMissing: 'Information adhuri hai',
  feedbackReasonIrrelevant: 'Result relevant nahi hai',
  feedbackReasonCitation: 'Citation galat hai',
  feedbackReasonLanguage: 'Galat language',
  feedbackReasonOther: 'Kuch aur',
  feedbackCommentLabel: 'Kuch aur kehna chahenge? (optional)',
  feedbackCommentHint: 'Kripya OTP, card number, account number ya password na likhein. Aise comments reject kiye jaate hain, store nahi hote.',
  feedbackSubmit: 'Feedback bhejein',
  feedbackSubmitting: 'Bheja ja raha hai…',
  feedbackWithdraw: 'Wapas lein',
  feedbackWithdrawn: 'Feedback wapas le liya gaya.',
  feedbackFailed: 'Feedback save nahi ho saka.',
  feedbackNotTraining: 'Feedback team padhti hai. Ise banking information nahi maana jaata aur yeh apne aap training data nahi banta.',
  voiceStart: 'Bolkar sawaal record karein',
  voiceStop: 'Recording rokein aur likhein',
  voiceCancel: 'Radd karein',
  voiceTranscribing: 'Likha ja raha hai…',
  voiceReview: 'Bhejne se pehle transcription check kar lein. Kuch galat suna gaya ho to theek kar dein.',
  voiceDismiss: 'Hatayein',
}

const TABLE: Record<Language, Strings> = {
  en,
  hi,
  'hi-latn': hinglish,
}

export function stringsFor(language: Language): Strings {
  return TABLE[language] ?? en
}

export function languageLabel(language: Language): string {
  return LANGUAGES.find((item) => item.value === language)?.label ?? language
}
