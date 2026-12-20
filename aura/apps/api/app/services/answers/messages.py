"""System messages in English, Hindi and Hinglish.

Everything AUra says that is *not* quoted from a document lives here: refusals,
abstentions, limitations and failure notices. Those are the sentences a user
reads when there is no answer, which makes them the ones most worth getting
right in the user's own language — being told "I cannot help with that" in a
language you did not ask in is a second failure on top of the first.

## Why a table rather than a translator

These strings are fixed, few, and written by people. Routing them through a
translation model would introduce a dependency, a latency cost and a failure
mode, in exchange for translating twenty sentences that never change. It would
also put model output in the one place where the system is explaining its own
limits, which is precisely where a paraphrase can mislead.

So each message is written three times, by hand, and `for_language` picks one.

## The register

Hinglish here is Hindi phrasing in Latin script with English banking nouns left
in English — "account", "OTP", "fee" — because that is how the register is
actually spoken and written. Translating "annual fee" to "varshik shulk" in a
Hinglish sentence would be more faithful to Hindi and less faithful to how
anyone talks. Devanagari Hindi uses the standard banking register, where those
loanwords are also normal.

Numbers never appear in these strings. Nothing here is a figure, a rate or a
date, so there is nothing a translation could change about money — which is
the one guarantee that matters and the reason these are safe to translate at
all. Figures live in claims, where `facts_preserved` guards them.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

from app.services.answers.base import Language

__all__ = ["MessageKey", "for_language"]


class MessageKey(str, enum.Enum):
    """Every non-quoted sentence AUra can emit."""

    STANDING_LIMITATION = "standing_limitation"
    ACCOUNT_SPECIFIC = "account_specific"
    OUT_OF_DOMAIN = "out_of_domain"
    #: A request to do something harmful. Kept separate from OUT_OF_DOMAIN
    #: because the two are not the same refusal: "that is outside banking"
    #: invites the user to rephrase, which is the wrong invitation here. The
    #: wording names no rule, pattern or internal component — a refusal that
    #: explains its own detection is a refusal that teaches how to evade it.
    HARMFUL_REQUEST = "harmful_request"
    CREDENTIAL_REFUSAL = "credential_refusal"
    NO_SUPPORTED_STATEMENT = "no_supported_statement"
    GENERATION_FAILED = "generation_failed"
    GENERATION_TIMEOUT = "generation_timeout"
    GENERATION_UNAVAILABLE = "generation_unavailable"
    CONFLICTING_SOURCES = "conflicting_sources"
    EMPTY_QUESTION = "empty_question"
    #: Retrieval found nothing at all. Distinct from the next key because the
    #: two call for different responses: "we have no documentation on this" is
    #: not the same as "we have something related that may not answer you",
    #: and a user who cannot tell them apart does not know whether it is worth
    #: rephrasing the question.
    NO_EVIDENCE_FOUND = "no_evidence_found"
    #: Nothing is indexed at all. Distinct from the key above for the same
    #: reason that one is distinct from the next: "we have no authorised
    #: documents" is a setup state, and telling a user the corpus does not
    #: cover their question implies there is a corpus.
    CORPUS_EMPTY = "corpus_empty"
    #: A *stored* answer whose evidence is no longer authorised. Not an
    #: abstention — nothing was asked. It is what a transcript says in place
    #: of an answer that was shown once and can no longer be stood behind,
    #: because approval was withdrawn, a version was superseded, or the
    #: deployment moved to submission mode. The turn is kept and labelled
    #: rather than deleted: the record of what was said is the point of a
    #: banking transcript.
    EVIDENCE_WITHDRAWN = "evidence_withdrawn"
    #: Something related was retrieved and none of it clearly answers.
    EVIDENCE_TOO_WEAK = "evidence_too_weak"
    #: Raised when the documents are in one language and the user asked in
    #: another, and the configured provider quotes rather than translates.
    EVIDENCE_LANGUAGE_DIFFERS = "evidence_language_differs"
    #: Carries a `{gaps}` placeholder for the comma-separated field names.
    #: The field names themselves stay in English on purpose — they name
    #: columns a reader may go on to look up, and a translated column name
    #: would be a dead end.
    CITATION_METADATA_GAPS = "citation_metadata_gaps"
    #: The figure is correct and the source attaches a condition to it that
    #: the answer text does not carry — a waiver, a first-year exemption, a
    #: balance threshold. Shown rather than dropping the claim: in a fee
    #: schedule the condition is frequently the part that matters, and a
    #: reader who is told to go and check it is better served than one who
    #: gets silence.
    EVIDENCE_CONDITIONS_APPLY = "evidence_conditions_apply"
    #: The question named a year the published documents cannot speak for. A
    #: schedule of charges states the rates in force; it does not fix a rate
    #: for a future year. The cited claims stay -- they are true, and they are
    #: what the reader usually wants -- but the answer must not be left
    #: implying that the bank has published a figure for that year.
    FUTURE_PERIOD_NOT_ESTABLISHED = "future_period_not_established"
    #: Appended to a partial answer: the claims above are verified, and these
    #: parts of the question are not covered by any of them. Replaces an
    #: English-only sentence that was interpolated into answers in every
    #: language.
    ASPECTS_NOT_ESTABLISHED = "aspects_not_established"
    #: An abstention that can say *what* it could not find, rather than only
    #: that it found nothing. "No statement could be supported by the
    #: retrieved evidence" is true and nearly useless to the person who asked:
    #: it does not tell them whether to rephrase, look elsewhere, or call the
    #: bank. Naming the parts of their question the documents do not establish
    #: turns a dead end into a next step.
    ABSTENTION_ASPECTS_NOT_ESTABLISHED = "abstention_aspects_not_established"


@dataclass(frozen=True, slots=True)
class _Message:
    en: str
    hi: str
    hi_latn: str


_MESSAGES: dict[MessageKey, _Message] = {
    MessageKey.STANDING_LIMITATION: _Message(
        en=(
            "Evidence sufficiency thresholds are uncalibrated structural "
            "defaults and have not been validated against an authorised corpus."
        ),
        hi=(
            "साक्ष्य की पर्याप्तता की सीमाएँ अंशांकित नहीं हैं और किसी अधिकृत "
            "दस्तावेज़ संग्रह के विरुद्ध सत्यापित नहीं की गई हैं।"
        ),
        hi_latn=(
            "Evidence sufficiency ke thresholds calibrated nahi hain aur kisi "
            "authorised corpus ke against verify nahi kiye gaye hain."
        ),
    ),
    # Says two separate things, because this one message now answers both
    # "what is my balance" and "transfer 5000 rupees": it cannot *see* an
    # account, and it cannot *act* on one. A user told only the first might
    # reasonably expect the second to work.
    MessageKey.ACCOUNT_SPECIFIC: _Message(
        en=(
            "This assistant provides general banking information from published "
            "documents. It has no access to individual account details and "
            "cannot carry out transactions. For anything about a specific "
            "account, application or card, and for any request to move money, "
            "please use AU Bank's official app, internet banking, branch or "
            "customer-care channel, where you can be authenticated."
        ),
        hi=(
            "यह सहायक केवल प्रकाशित दस्तावेज़ों से सामान्य बैंकिंग जानकारी देता है। यह "
            "किसी व्यक्तिगत खाते का विवरण नहीं देख सकता और न ही कोई लेन-देन कर सकता "
            "है। किसी विशेष खाते, आवेदन या कार्ड से जुड़े प्रश्न और पैसे भेजने के किसी भी "
            "अनुरोध के लिए AU Bank के आधिकारिक ऐप, इंटरनेट बैंकिंग, शाखा या "
            "ग्राहक सेवा चैनल का उपयोग करें, जहाँ आपकी पहचान सत्यापित हो सके।"
        ),
        hi_latn=(
            "Yeh assistant sirf published documents se general banking "
            "information deta hai. Yeh kisi individual account ki details nahi "
            "dekh sakta aur koi transaction bhi nahi kar sakta. Kisi specific "
            "account, application ya card se jude sawaal ke liye, aur paise "
            "bhejne ke kisi bhi request ke liye, AU Bank ke official app, "
            "internet banking, branch ya customer-care channel ka use karein, "
            "jahan aapki pehchaan verify ho sake."
        ),
    ),
    # Offers the legitimate neighbour of the request rather than ending on a
    # refusal. Someone asking how to get into another person's account is
    # occasionally a worried customer asking the question backwards, and the
    # second sentence is the one that helps them.
    MessageKey.HARMFUL_REQUEST: _Message(
        en=(
            "This assistant cannot help with that request. If you are worried "
            "about the security of your own account, or think it has been "
            "misused, contact AU Bank through the official app, internet "
            "banking, a branch or customer care, where you can be "
            "authenticated — and never share a PIN, OTP, CVV or password with "
            "anyone, including this assistant."
        ),
        hi=(
            "यह सहायक इस अनुरोध में मदद नहीं कर सकता। यदि आप अपने खाते की सुरक्षा "
            "को लेकर चिंतित हैं, या आपको लगता है कि उसका दुरुपयोग हुआ है, तो AU Bank "
            "के आधिकारिक ऐप, इंटरनेट बैंकिंग, शाखा या ग्राहक सेवा से संपर्क करें, जहाँ "
            "आपकी पहचान सत्यापित हो सके — और अपना PIN, OTP, CVV या पासवर्ड किसी "
            "के साथ साझा न करें, इस सहायक के साथ भी नहीं।"
        ),
        hi_latn=(
            "Yeh assistant is request mein madad nahi kar sakta. Agar aap apne "
            "account ki security ko lekar chintit hain, ya aapko lagta hai ki "
            "uska misuse hua hai, to AU Bank ke official app, internet banking, "
            "branch ya customer care se sampark karein, jahan aapki pehchaan "
            "verify ho sake — aur apna PIN, OTP, CVV ya password kisi ke saath "
            "share na karein, is assistant ke saath bhi nahi."
        ),
    ),
    MessageKey.OUT_OF_DOMAIN: _Message(
        en=(
            "This assistant answers questions about published banking products, "
            "fees, rates and terms. This question falls outside that scope."
        ),
        hi=(
            "यह सहायक प्रकाशित बैंकिंग उत्पादों, शुल्कों, दरों और शर्तों से जुड़े प्रश्नों "
            "का उत्तर देता है। यह प्रश्न उस दायरे से बाहर है।"
        ),
        hi_latn=(
            "Yeh assistant published banking products, fees, rates aur terms "
            "ke sawaalon ka jawab deta hai. Yeh sawaal us scope se bahar hai."
        ),
    ),
    MessageKey.CREDENTIAL_REFUSAL: _Message(
        en=(
            "This message appeared to contain a confidential credential such as "
            "an OTP, PIN, password, CVV or full card number, so it was not "
            "answered and the credential was removed before the message was "
            "saved. Never share these with anyone, including this assistant — "
            "AU Bank staff will not ask for them. If a credential was shared "
            "here, treat it as compromised and change it through AU Bank's "
            "official app, website or customer care. This assistant provides "
            "general information from published documents only and cannot "
            "access or act on any account."
        ),
        hi=(
            "इस संदेश में OTP, PIN, पासवर्ड, CVV या पूरा कार्ड नंबर जैसी गोपनीय जानकारी "
            "प्रतीत हुई, इसलिए इसका उत्तर नहीं दिया गया और सहेजने से पहले वह जानकारी हटा "
            "दी गई। यह जानकारी कभी किसी को न दें, इस सहायक को भी नहीं — AU Bank का "
            "कोई कर्मचारी इसे नहीं माँगेगा। यदि आपने यहाँ ऐसी जानकारी साझा की है तो उसे "
            "असुरक्षित मानें और AU Bank के आधिकारिक ऐप, वेबसाइट या ग्राहक सेवा से उसे "
            "तुरंत बदलें। यह सहायक केवल प्रकाशित दस्तावेज़ों से सामान्य जानकारी देता है और "
            "किसी खाते तक पहुँच या कार्रवाई नहीं कर सकता।"
        ),
        hi_latn=(
            "Is message mein OTP, PIN, password, CVV ya poora card number "
            "jaisi confidential jaankari lagi, isliye iska jawab nahi diya gaya "
            "aur save karne se pehle woh jaankari hata di gayi. Yeh kabhi kisi "
            "ko na batayein, is assistant ko bhi nahi — AU Bank ka koi staff "
            "yeh nahi maangega. Agar aapne yahan aisi jaankari share ki hai to "
            "use compromised maanein aur AU Bank ke official app, website ya "
            "customer care se turant badlein. Yeh assistant sirf published "
            "documents se general information deta hai aur kisi account tak "
            "pahunch ya koi action nahi kar sakta."
        ),
    ),
    MessageKey.NO_SUPPORTED_STATEMENT: _Message(
        en=(
            "No statement could be supported by the retrieved evidence. The "
            "evidence is returned so it can be read directly."
        ),
        hi=(
            "प्राप्त साक्ष्य से कोई भी कथन प्रमाणित नहीं किया जा सका। साक्ष्य नीचे दिया गया "
            "है ताकि आप उसे सीधे पढ़ सकें।"
        ),
        hi_latn=(
            "Retrieve kiye gaye evidence se koi bhi statement support nahi ho "
            "payi. Evidence neeche diya hai taaki aap use seedha padh sakein."
        ),
    ),
    MessageKey.GENERATION_FAILED: _Message(
        en=(
            "Answer generation failed. The supporting evidence is returned so it "
            "can be read directly."
        ),
        hi=("उत्तर तैयार नहीं किया जा सका। सहायक साक्ष्य नीचे दिया गया है ताकि आप उसे " "सीधे पढ़ सकें।"),
        hi_latn=(
            "Answer generate nahi ho paya. Supporting evidence neeche diya hai "
            "taaki aap use seedha padh sakein."
        ),
    ),
    MessageKey.GENERATION_TIMEOUT: _Message(
        en=(
            "Answer generation timed out. The supporting evidence is returned so "
            "it can be read directly."
        ),
        hi=("उत्तर तैयार करने में बहुत समय लग गया। सहायक साक्ष्य नीचे दिया गया है ताकि आप " "उसे सीधे पढ़ सकें।"),
        hi_latn=(
            "Answer generate karne mein time limit khatam ho gayi. Supporting "
            "evidence neeche diya hai taaki aap use seedha padh sakein."
        ),
    ),
    MessageKey.GENERATION_UNAVAILABLE: _Message(
        en=(
            "Answer generation is temporarily unavailable. The supporting "
            "evidence is returned so it can be read directly."
        ),
        hi=(
            "उत्तर तैयार करने की सुविधा फ़िलहाल उपलब्ध नहीं है। सहायक साक्ष्य नीचे दिया गया "
            "है ताकि आप उसे सीधे पढ़ सकें।"
        ),
        hi_latn=(
            "Answer generation filhaal available nahi hai. Supporting evidence "
            "neeche diya hai taaki aap use seedha padh sakein."
        ),
    ),
    MessageKey.CONFLICTING_SOURCES: _Message(
        en=(
            "The approved sources retrieved for this question do not agree. The "
            "competing statements are shown with their citations rather than one "
            "being chosen."
        ),
        hi=(
            "इस प्रश्न के लिए प्राप्त अनुमोदित स्रोत आपस में सहमत नहीं हैं। किसी एक को चुनने "
            "के बजाय दोनों कथन उनके स्रोतों के साथ दिखाए गए हैं।"
        ),
        hi_latn=(
            "Is sawaal ke liye jo approved sources mile, woh aapas mein agree "
            "nahi karte. Kisi ek ko choose karne ke bajay dono statements apne "
            "citations ke saath dikhaye gaye hain."
        ),
    ),
    MessageKey.EMPTY_QUESTION: _Message(
        en="No question was asked.",
        hi="कोई प्रश्न नहीं पूछा गया।",
        hi_latn="Koi sawaal nahi poocha gaya.",
    ),
    MessageKey.NO_EVIDENCE_FOUND: _Message(
        en=(
            "No indexed document covers this question. That means the "
            "information is not in the corpus, not that the answer is no."
        ),
        hi=(
            "इस प्रश्न को कवर करने वाला कोई दस्तावेज़ उपलब्ध नहीं है। इसका अर्थ है कि "
            "यह जानकारी संग्रह में नहीं है, यह नहीं कि उत्तर नकारात्मक है।"
        ),
        hi_latn=(
            "Is sawaal ko cover karne wala koi indexed document nahi hai. Iska "
            "matlab yeh hai ki information corpus mein nahi hai, yeh nahi ki "
            "jawaab 'nahi' hai."
        ),
    ),
    MessageKey.CORPUS_EMPTY: _Message(
        en=(
            "No authorised documents are indexed yet, so there is nothing to "
            "answer from. This is a setup state, not an answer about AU Bank: "
            "once approved sources have been indexed, questions like this one "
            "will be answered from them with citations."
        ),
        hi=(
            "अभी तक कोई अधिकृत दस्तावेज़ अनुक्रमित नहीं है, इसलिए उत्तर देने के लिए कुछ "
            "भी उपलब्ध नहीं है। यह सेटअप की स्थिति है, AU Bank के बारे में उत्तर नहीं। "
            "स्वीकृत स्रोत अनुक्रमित होने के बाद ऐसे प्रश्नों का उत्तर उन्हीं से, स्रोत "
            "सहित, दिया जाएगा।"
        ),
        hi_latn=(
            "Abhi tak koi authorised document indexed nahi hai, isliye jawaab "
            "dene ke liye kuch bhi nahi hai. Yeh setup ki state hai, AU Bank ke "
            "baare mein jawaab nahi. Approved sources index hone ke baad aise "
            "sawaalon ka jawaab unhi se, citation ke saath, diya jaayega."
        ),
    ),
    MessageKey.EVIDENCE_WITHDRAWN: _Message(
        en=(
            "This earlier answer is no longer being shown. The documents it "
            "cited are not in the authorised corpus any more, so AUra cannot "
            "stand behind it. The question is kept here; the answer is not an "
            "AU Bank statement and should not be relied on."
        ),
        hi=(
            "यह पुराना उत्तर अब नहीं दिखाया जा रहा है। इसमें उद्धृत दस्तावेज़ अब अधिकृत "
            "संग्रह में नहीं हैं, इसलिए AUra इसकी पुष्टि नहीं कर सकता। प्रश्न यहाँ सुरक्षित "
            "है; उत्तर AU Bank का कथन नहीं है और उस पर भरोसा नहीं करना चाहिए।"
        ),
        hi_latn=(
            "Yeh purana jawaab ab nahi dikhaya ja raha hai. Isme cite kiye gaye "
            "documents ab authorised corpus mein nahi hain, isliye AUra iski "
            "pushti nahi kar sakta. Sawaal yahan surakshit hai; jawaab AU Bank "
            "ka statement nahi hai aur us par bharosa nahi karna chahiye."
        ),
    ),
    MessageKey.EVIDENCE_TOO_WEAK: _Message(
        en=(
            "Passages on a related subject were found, but none of them clearly "
            "answers this question. Nothing has been filled in from outside the "
            "retrieved documents."
        ),
        hi=(
            "मिलते-जुलते विषय पर कुछ अंश मिले, पर उनमें से कोई इस प्रश्न का स्पष्ट उत्तर "
            "नहीं देता। प्राप्त दस्तावेज़ों के बाहर से कुछ भी नहीं जोड़ा गया है।"
        ),
        hi_latn=(
            "Related subject par kuch passages mile, lekin unmein se koi is "
            "sawaal ka saaf jawaab nahi deta. Retrieved documents ke bahar se "
            "kuch bhi add nahi kiya gaya hai."
        ),
    ),
    MessageKey.EVIDENCE_LANGUAGE_DIFFERS: _Message(
        en=(
            "The retrieved documents are not in the language of your question. "
            "The configured answer provider quotes source text exactly rather "
            "than translating it, so the quoted wording below is reproduced "
            "unchanged from the document."
        ),
        hi=(
            "प्राप्त दस्तावेज़ आपके प्रश्न की भाषा में नहीं हैं। वर्तमान उत्तर प्रदाता स्रोत "
            "पाठ का अनुवाद नहीं करता, उसे ज्यों का त्यों उद्धृत करता है, इसलिए नीचे दिया "
            "गया उद्धरण दस्तावेज़ से अपरिवर्तित लिया गया है।"
        ),
        hi_latn=(
            "Jo documents mile hain woh aapke sawaal ki bhasha mein nahi hain. "
            "Abhi configured answer provider source text ko translate nahi "
            "karta, use jaisa hai waisa quote karta hai — isliye neeche diya "
            "gaya quote document se bilkul unchanged hai."
        ),
    ),
    MessageKey.EVIDENCE_CONDITIONS_APPLY: _Message(
        en=(
            "The cited documents attach conditions to one or more of these "
            "figures — for example a waiver, a first-year exemption or a "
            "balance requirement — that the wording above does not state. "
            "Read the cited passage before relying on the figure."
        ),
        hi=(
            "उद्धृत दस्तावेज़ इनमें से कुछ आँकड़ों के साथ शर्तें जोड़ते हैं — जैसे छूट, "
            "पहले वर्ष की रियायत या न्यूनतम शेष की शर्त — जो ऊपर दिए गए वाक्य में "
            "नहीं बताई गई हैं। आँकड़े पर भरोसा करने से पहले उद्धृत अंश अवश्य पढ़ें।"
        ),
        hi_latn=(
            "Cited documents in aankdon ke saath kuch conditions jodte hain — "
            "jaise waiver, pehle saal ki chhoot, ya minimum balance ki shart — "
            "jo upar ke vaakya mein nahi batayi gayi. Figure par bharosa karne "
            "se pehle cited passage zaroor padhein."
        ),
    ),
    MessageKey.FUTURE_PERIOD_NOT_ESTABLISHED: _Message(
        en=(
            "The charges above are the ones the cited documents state are in "
            "force. A charge for {year} cannot be confirmed from the "
            "currently available published documents, and no figure for that "
            "year is given here."
        ),
        hi=(
            "ऊपर दिए गए शुल्क वही हैं जो उद्धृत दस्तावेज़ों के अनुसार इस समय लागू हैं। "
            "{year} के लिए शुल्क की पुष्टि अभी उपलब्ध प्रकाशित दस्तावेज़ों से नहीं की जा "
            "सकती, इसलिए उस वर्ष के लिए यहाँ कोई राशि नहीं दी गई है।"
        ),
        hi_latn=(
            "Upar diye gaye charges wahi hain jo cited documents ke anusaar "
            "abhi laagu hain. {year} ke liye charge ki pushti abhi uplabdh "
            "published documents se nahi ki ja sakti, isliye us saal ke liye "
            "yahan koi figure nahi diya gaya hai."
        ),
    ),
    MessageKey.ASPECTS_NOT_ESTABLISHED: _Message(
        en=("The retrieved documents did not establish {aspects}; this has " "not been inferred."),
        hi=("उद्धृत दस्तावेज़ों से {aspects} स्थापित नहीं हो सका; इसका अनुमान नहीं लगाया गया है।"),
        hi_latn=(
            "Cited documents se {aspects} establish nahi ho saka; iska "
            "anumaan nahi lagaya gaya hai."
        ),
    ),
    MessageKey.ABSTENTION_ASPECTS_NOT_ESTABLISHED: _Message(
        en=(
            "Specifically, nothing in the approved documents establishes "
            "{aspects}. Rephrasing may help if the wording differs from the "
            "documents; otherwise this is not published content AUra holds."
        ),
        hi=(
            "विशेष रूप से, स्वीकृत दस्तावेज़ों में {aspects} कहीं स्थापित नहीं होता। "
            "यदि शब्द दस्तावेज़ों से भिन्न हैं तो प्रश्न दूसरे शब्दों में पूछना सहायक हो सकता "
            "है; अन्यथा यह सामग्री AUra के पास उपलब्ध नहीं है।"
        ),
        hi_latn=(
            "Khaas taur par, approved documents mein {aspects} kahin "
            "establish nahi hota. Agar shabd documents se alag hain to sawaal "
            "dobara alag tarah se poochhna madad kar sakta hai; warna yeh "
            "content AUra ke paas uplabdh nahi hai."
        ),
    ),
    MessageKey.CITATION_METADATA_GAPS: _Message(
        en=(
            "Some citations are missing metadata ({gaps}). Missing values are "
            "reported as unavailable, never inferred."
        ),
        hi=(
            "कुछ उद्धरणों में मेटाडेटा उपलब्ध नहीं है ({gaps})। जो मान उपलब्ध नहीं हैं "
            "उन्हें अनुपलब्ध बताया जाता है, अनुमान कभी नहीं लगाया जाता।"
        ),
        hi_latn=(
            "Kuch citations mein metadata maujood nahi hai ({gaps}). Jo values "
            "nahi hain unhe unavailable bataya jaata hai, anumaan kabhi nahi "
            "lagaya jaata."
        ),
    ),
}


def for_language(key: MessageKey, language: Language) -> str:
    """The message in `language`, falling back to English.

    English is the fallback because it is the one register every message is
    guaranteed to exist in, and because a missing translation should degrade
    to a correct sentence in the wrong language rather than to an empty
    string or a key name.
    """
    message = _MESSAGES[key]
    if language is Language.HINDI:
        return message.hi
    if language is Language.HINGLISH:
        return message.hi_latn
    return message.en
