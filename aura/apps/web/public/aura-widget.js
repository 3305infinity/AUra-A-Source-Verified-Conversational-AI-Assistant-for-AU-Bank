(function(){"use strict";class w extends Error{constructor(e,t,a=0,i=null){super(e),this.name="AuraApiError",this.kind=t,this.status=a,this.retryAfter=i}}function I(n){return n===401||n===403?"unauthorised":n===404?"not_found":n===429?"rate_limited":n>=500?"server":"unknown"}class B{constructor(e,t){this.session=null,this.opening=null,this.controller=new AbortController,this.destroyed=!1,this.baseUrl=e,this.widgetId=t}destroy(){this.destroyed=!0,this.session=null,this.opening=null,this.controller.abort()}url(e){return`${this.baseUrl}/api/v1/widget/${encodeURIComponent(this.widgetId)}${e}`}async send(e,t,a){const i={Accept:"application/json"};t.body!==void 0&&(i["Content-Type"]="application/json"),a&&(i.Authorization=`Bearer ${a}`);let o;try{o=await fetch(this.url(e),{...t,headers:i,signal:this.controller.signal,credentials:"omit",mode:"cors"})}catch(s){throw this.destroyed||(s==null?void 0:s.name)==="AbortError"?new w("Widget was destroyed.","blocked"):new w("The assistant could not be reached. This can be a network problem, or the page may be blocking the request.",navigator.onLine===!1?"offline":"blocked")}return o}async fail(e){var o;const t=e.headers.get("Retry-After"),a=t?Number.parseInt(t,10):null;let i=`Request failed (${e.status}).`;try{const s=await e.json();typeof((o=s==null?void 0:s.error)==null?void 0:o.message)=="string"&&(i=s.error.message)}catch{}return new w(i,I(e.status),e.status,Number.isFinite(a)?a:null)}async loadConfig(){const e=await this.send("/config",{method:"GET"},null);if(!e.ok)throw await this.fail(e);return await e.json()}async openSession(){if(this.opening)return this.opening;this.opening=(async()=>{const e=await this.send("/session",{method:"POST"},null);if(!e.ok)throw await this.fail(e);const t=await e.json();return{token:t.token,expiresAt:Date.now()+t.expires_in*1e3}})();try{return this.session=await this.opening,this.session}finally{this.opening=null}}async token(){const e=this.session?this.session.expiresAt-(this.session.expiresAt-Date.now())/2:0;return(!this.session||Date.now()>=e)&&await this.openSession(),this.session.token}async authed(e,t){let a=await this.send(e,t,await this.token());return a.status===401&&(this.session=null,a=await this.send(e,t,await this.token())),a}async startConversation(){const e=await this.authed("/conversations",{method:"POST"});if(!e.ok)throw await this.fail(e);return(await e.json()).id}async ask(e,t,a,i){const o=await this.authed(`/conversations/${encodeURIComponent(e)}/messages`,{method:"POST",body:JSON.stringify({question:t,...a?{language:a}:{},client_message_id:i})});if(!o.ok)throw await this.fail(o);const s=await o.json();return{user:s.user_message,assistant:s.assistant_message}}async sendFeedback(e,t){const a=await this.authed(`/messages/${encodeURIComponent(e)}/feedback`,{method:"PUT",body:JSON.stringify({rating:t?"helpful":"not_helpful"})});if(!a.ok)throw await this.fail(a)}}class d extends Error{constructor(e){super(`[AuraWidget] ${e}`),this.name="AuraConfigError"}}const H=/^[A-Za-z0-9_-]{16,64}$/,_=["en","hi","hi-latn"];function j(n){if(typeof n!="string"||n.trim()==="")throw new d("apiBaseUrl is required and must be a string.");let e;try{e=new URL(n.trim())}catch{throw new d(`apiBaseUrl must be an absolute URL such as https://api.example.com (got ${JSON.stringify(n)}).`)}if(e.protocol!=="https:"&&e.protocol!=="http:")throw new d(`apiBaseUrl must use http or https, not ${e.protocol}`);return`${e.origin}${e.pathname.replace(/\/+$/,"")}`}function q(n){if(n==null)return null;if(typeof n=="string"){const e=document.querySelector(n);if(!e)throw new d(`container selector ${JSON.stringify(n)} matched no element. Mount after the element exists, or omit container to float the widget.`);return e}if(typeof n=="object"&&n.nodeType===1)return n;throw new d("container must be a CSS selector or an element.")}function F(n){var a,i;if(!n||typeof n!="object")throw new d("init() requires an options object.");const{widgetId:e}=n;if(typeof e!="string"||!H.test(e))throw new d("widgetId is required and must be the id from your AUra dashboard.");const t=n.language===void 0||n.language===null?null:_.includes(n.language)?n.language:(()=>{throw new d(`language must be one of ${_.join(", ")} (got ${JSON.stringify(n.language)}).`)})();for(const o of["onReady","onError"]){const s=n[o];if(s!=null&&typeof s!="function")throw new d(`${o} must be a function if provided.`)}return{widgetId:e,apiBaseUrl:j(n.apiBaseUrl),container:q(n.container),language:t,startOpen:typeof n.startOpen=="boolean"?n.startOpen:null,onReady:(a=n.onReady)!=null?a:null,onError:(i=n.onError)!=null?i:null}}function N(n){return typeof n!="string"?null:/^#[0-9a-fA-F]{6}$/.test(n)?n:null}function A(n){if(typeof n!="string"||n==="")return null;try{const e=new URL(n);return e.protocol==="https:"?e.href:null}catch{return null}}function P(n){if(typeof n!="string"||n==="")return null;try{const e=new URL(n);return e.protocol==="https:"||e.protocol==="http:"?e.href:null}catch{return null}}const L={launcher:"Ask AUra",launcherOpen:"Close the assistant",panelLabel:"AUra banking assistant",assistantName:"AUra",welcome:"Ask me about AU Bank products, fees, eligibility and rates.",inputLabel:"Your question",inputPlaceholder:"Ask a question…",send:"Send",sending:"Sending",thinking:"Looking through the documents…",close:"Close",suggestionsLabel:"Suggested questions",sources:"Sources",sourceOpens:"opens in a new tab",officialLinks:"Official pages",conflictHeading:"Sources disagree",limitationsHeading:"Worth knowing",unansweredHeading:"Not established",helpful:"Helpful",notHelpful:"Not helpful",feedbackThanks:"Thank you — this is recorded for review.",feedbackFailed:"Could not record that. Please try again.",retry:"Try again",errorOffline:"You appear to be offline. Check your connection and try again.",errorBlocked:"The assistant could not be reached. The page may be blocking the request.",errorRateLimited:"Too many questions just now. Please wait a moment.",errorServer:"The assistant is temporarily unavailable. Please try again shortly.",errorUnknown:"Something went wrong. Please try again.",errorConfig:"This assistant is not available on this page.",limitReached:"This conversation has reached its limit. Reload the page to start a new one.",languageLabel:"Language",newMessage:"New reply from AUra",effectiveFrom:"Effective from",noAccountAccess:"AUra cannot see your account or make transactions. Use AU Bank’s app, internet banking or a branch for anything account-specific."},D={launcher:"AUra से पूछें",launcherOpen:"सहायक बंद करें",panelLabel:"AUra बैंकिंग सहायक",assistantName:"AUra",welcome:"AU Bank के उत्पाद, शुल्क, पात्रता और ब्याज दरों के बारे में पूछें।",inputLabel:"आपका प्रश्न",inputPlaceholder:"अपना प्रश्न लिखें…",send:"भेजें",sending:"भेजा जा रहा है",thinking:"दस्तावेज़ों में देखा जा रहा है…",close:"बंद करें",suggestionsLabel:"सुझाए गए प्रश्न",sources:"स्रोत",sourceOpens:"नए टैब में खुलता है",officialLinks:"आधिकारिक पृष्ठ",conflictHeading:"स्रोतों में अंतर है",limitationsHeading:"ध्यान देने योग्य",unansweredHeading:"पुष्ट नहीं",helpful:"उपयोगी",notHelpful:"उपयोगी नहीं",feedbackThanks:"धन्यवाद — इसे समीक्षा के लिए दर्ज कर लिया गया है।",feedbackFailed:"दर्ज नहीं हो सका। कृपया फिर प्रयास करें।",retry:"फिर प्रयास करें",errorOffline:"आप ऑफ़लाइन लग रहे हैं। कनेक्शन जाँचकर फिर प्रयास करें।",errorBlocked:"सहायक तक नहीं पहुँचा जा सका। यह पृष्ठ अनुरोध रोक रहा हो सकता है।",errorRateLimited:"अभी बहुत प्रश्न आ गए हैं। कृपया थोड़ी प्रतीक्षा करें।",errorServer:"सहायक फ़िलहाल उपलब्ध नहीं है। कृपया कुछ देर बाद प्रयास करें।",errorUnknown:"कुछ गड़बड़ हुई। कृपया फिर प्रयास करें।",errorConfig:"यह सहायक इस पृष्ठ पर उपलब्ध नहीं है।",limitReached:"यह बातचीत अपनी सीमा तक पहुँच गई है। नई शुरू करने के लिए पृष्ठ पुनः लोड करें।",languageLabel:"भाषा",newMessage:"AUra का नया उत्तर",effectiveFrom:"प्रभावी तिथि",noAccountAccess:"AUra आपका खाता नहीं देख सकता और न ही कोई लेन-देन कर सकता है। खाते से जुड़ी किसी भी बात के लिए AU Bank के ऐप, इंटरनेट बैंकिंग या शाखा का उपयोग करें।"},U={launcher:"AUra se poochhein",launcherOpen:"Assistant band karein",panelLabel:"AUra banking assistant",assistantName:"AUra",welcome:"AU Bank ke products, charges, eligibility aur interest rates ke baare mein poochhein.",inputLabel:"Aapka sawaal",inputPlaceholder:"Apna sawaal likhein…",send:"Bhejein",sending:"Bheja ja raha hai",thinking:"Documents mein dekha ja raha hai…",close:"Band karein",suggestionsLabel:"Sujhaye gaye sawaal",sources:"Sources",sourceOpens:"naye tab mein khulta hai",officialLinks:"Official pages",conflictHeading:"Sources mein antar hai",limitationsHeading:"Dhyaan dene yogya",unansweredHeading:"Confirm nahi hua",helpful:"Useful",notHelpful:"Useful nahi",feedbackThanks:"Dhanyavaad — review ke liye record kar liya gaya hai.",feedbackFailed:"Record nahi ho saka. Kripya phir try karein.",retry:"Phir try karein",errorOffline:"Aap offline lag rahe hain. Connection check karke phir try karein.",errorBlocked:"Assistant tak nahi pahuncha ja saka. Yeh page request rok raha ho sakta hai.",errorRateLimited:"Abhi bahut sawaal aa gaye hain. Kripya thodi der rukein.",errorServer:"Assistant filhaal available nahi hai. Kripya kuch der baad try karein.",errorUnknown:"Kuch gadbad hui. Kripya phir try karein.",errorConfig:"Yeh assistant is page par available nahi hai.",limitReached:"Yeh baatcheet apni limit tak pahunch gayi hai. Nayi shuru karne ke liye page reload karein.",languageLabel:"Bhasha",newMessage:"AUra ka naya jawaab",effectiveFrom:"Effective from",noAccountAccess:"AUra aapka account nahi dekh sakta aur na hi koi transaction kar sakta hai. Account se judi kisi bhi baat ke liye AU Bank ke app, internet banking ya branch ka upyog karein."},W={en:L,hi:D,"hi-latn":U,hi_latn:U};function g(n){var e;return(e=S(n))!=null?e:"en"}function S(n){const e=(n!=null?n:"").toLowerCase().replace("_","-");return e==="en"||e==="hi"||e==="hi-latn"?e:null}function l(n,e){var t;return((t=W[n])!=null?t:L)[e]}function y(n){return n==="hi"?"hi":n==="hi-latn"||n==="hi_latn"?"hi-Latn":"en"}function r(n,e,t){const a=document.createElement(n);return e&&(a.className=e),t!==void 0&&(a.textContent=t),a}function C(n,e,t){const a=P(n);if(!a)return r("span",void 0,e);const i=r("a",void 0,e);i.href=a,i.target="_blank",i.rel="noopener noreferrer";const o=r("span","sr",` (${l(t,"sourceOpens")})`);return i.append(o),i}function M(n,e){var a,i;const t=[(i=(a=n.document_title)!=null?a:n.source_url)!=null?i:"Source"];return n.section_title&&t.push(n.section_title),typeof n.page_number=="number"&&t.push(`p. ${n.page_number}`),n.effective_date&&t.push(`${l(e,"effectiveFrom")} ${n.effective_date}`),t.join(" — ")}function K(n,e){if(!n.length)return null;const t=r("div","cites");t.append(r("div","cites__label",l(e,"sources")));const a=r("ul");for(const i of n){const o=r("li","cite");o.append(C(i.source_url,M(i,e),e)),a.append(o)}return t.append(a),t}function Y(n,e){if(!n.length)return null;const t=r("ul","claims");for(const a of n){const i=r("li","claim"),o=r("p","claim__text",a.text);a.continues_from_source===!0&&o.prepend(r("span","claim__continues","[the source sentence starts earlier…] ")),a.continues_in_source===!0&&o.append(r("span","claim__continues"," […continues in the source]")),i.append(o);const s=K(a.citations,e);s&&i.append(s),t.append(i)}return t}function x(n,e,t){if(!e.length)return null;const a=r("div",t?`block ${t}`:"block");a.append(r("p","block__heading",n));const i=r("ul");for(const o of e)i.append(r("li",void 0,o));return a.append(i),a}function G(n){var o;if(!n.length)return null;const e=r("table","block"),t=r("thead"),a=r("tr");a.append(r("th",void 0,""));for(const s of n[0].values)a.append(r("th",void 0,s.product));t.append(a),e.append(t);const i=r("tbody");for(const s of n){const u=r("tr");u.append(r("th",void 0,s.attribute));for(const c of s.values)u.append(r("td",void 0,(o=c.value)!=null?o:"—"));i.append(u)}return e.append(i),e}function J(n,e,t){var c,T,O,R,$;const a=(T=(c=e==null?void 0:e.answer)==null?void 0:c.language)!=null?T:t,i=r("div","msg msg--assistant");i.lang=y(a);const o=(O=e==null?void 0:e.answer)!=null?O:null;if(i.append(r("p","msg__text",n)),o){const p=Y(o.claims,a);p&&i.append(p);for(const m of o.conflicts){const z=x(l(a,"conflictHeading"),[m.explanation,...m.claims.map(ae=>ae.text)],"block--conflict");z&&i.append(z)}const f=x(l(a,"unansweredHeading"),o.unanswered_aspects);f&&i.append(f);const b=x(l(a,"limitationsHeading"),o.limitations);b&&i.append(b)}const s=G((R=e==null?void 0:e.comparison)!=null?R:[]);s&&i.append(s);const u=($=e==null?void 0:e.official_urls)!=null?$:[];if(u.length){const p=r("div","block");p.append(r("p","block__heading",l(a,"officialLinks")));const f=r("ul");for(const b of u){const m=r("li");m.append(C(b,b,a)),f.append(m)}p.append(f),i.append(p)}return(e==null?void 0:e.intent)==="account_handoff"&&i.append(r("p","feedback__note",l(a,"noAccountAccess"))),i}function Z(n,e){const t=r("div","msg msg--user");return t.lang=y(e),t.append(r("p","msg__text",n)),t}const Q="#6d28d9";function V(n){return`
:host {
  all: initial;
  --aura-accent: ${n};
  --aura-bg: #ffffff;
  --aura-fg: #18181b;
  --aura-muted: #52525b;
  --aura-border: #e4e4e7;
  --aura-surface: #f4f4f5;
  --aura-danger: #b91c1c;
  --aura-radius: 12px;
  --aura-font: system-ui, -apple-system, "Segoe UI", Roboto, "Noto Sans Devanagari", sans-serif;

  position: fixed;
  z-index: 2147483000;
  font-family: var(--aura-font);
  color: var(--aura-fg);
  line-height: 1.5;
  direction: ltr;
}

:host([data-aura-inline="true"]) {
  position: relative;
  inset: auto;
  z-index: auto;
  display: block;
  width: 100%;
  height: 100%;
}

:host([data-aura-position="bottom-right"]) { right: 16px; bottom: 16px; }
:host([data-aura-position="bottom-left"])  { left: 16px;  bottom: 16px; }

:host([data-aura-theme="dark"]) {
  --aura-bg: #18181b;
  --aura-fg: #fafafa;
  --aura-muted: #a1a1aa;
  --aura-border: #3f3f46;
  --aura-surface: #27272a;
  --aura-danger: #fca5a5;
}

/* Honour the OS preference only when the tenant chose "auto". A tenant who
   explicitly picked light or dark gets that on every device. */
@media (prefers-color-scheme: dark) {
  :host([data-aura-theme="auto"]) {
    --aura-bg: #18181b;
    --aura-fg: #fafafa;
    --aura-muted: #a1a1aa;
    --aura-border: #3f3f46;
    --aura-surface: #27272a;
    --aura-danger: #fca5a5;
  }
}

*, *::before, *::after { box-sizing: border-box; }

button {
  font: inherit;
  color: inherit;
  cursor: pointer;
  border: 0;
  background: none;
  margin: 0;
}

/* A visible focus ring is not decoration: without it the widget is unusable
   by keyboard, which is most of the accessibility requirement in one rule. */
:is(button, a, textarea, select):focus-visible {
  outline: 3px solid var(--aura-accent);
  outline-offset: 2px;
  border-radius: 6px;
}

.launcher {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 12px 18px;
  border-radius: 999px;
  background: var(--aura-accent);
  color: #ffffff;
  font-size: 15px;
  font-weight: 600;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.18);
  transition: transform 120ms ease;
}
.launcher:hover { transform: translateY(-1px); }
.launcher__icon { width: 20px; height: 20px; border-radius: 4px; }

.panel {
  display: flex;
  flex-direction: column;
  width: 380px;
  height: 560px;
  max-height: calc(100vh - 32px);
  background: var(--aura-bg);
  border: 1px solid var(--aura-border);
  border-radius: var(--aura-radius);
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.22);
  overflow: hidden;
}
:host([data-aura-inline="true"]) .panel {
  width: 100%;
  height: 100%;
  max-height: none;
  box-shadow: none;
}

.header {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  border-bottom: 1px solid var(--aura-border);
  background: var(--aura-surface);
}
.header__logo { width: 24px; height: 24px; border-radius: 6px; object-fit: contain; }
.header__name { font-weight: 650; font-size: 15px; flex: 1; }
.header__select {
  font: inherit;
  font-size: 12px;
  padding: 4px 6px;
  border-radius: 6px;
  border: 1px solid var(--aura-border);
  background: var(--aura-bg);
  color: var(--aura-fg);
}
.header__close { padding: 4px 8px; font-size: 18px; line-height: 1; color: var(--aura-muted); }

.log {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  /* Long URLs and Devanagari compounds both overflow a 380px column
     otherwise, and a horizontal scrollbar inside a chat panel reads as a
     rendering bug. */
  overflow-wrap: anywhere;
}

.msg { max-width: 92%; font-size: 14px; }
.msg--user {
  align-self: flex-end;
  background: var(--aura-accent);
  color: #ffffff;
  padding: 9px 12px;
  border-radius: 12px 12px 2px 12px;
}
.msg--assistant {
  align-self: flex-start;
  background: var(--aura-surface);
  padding: 10px 12px;
  border-radius: 12px 12px 12px 2px;
}
.msg__text { white-space: pre-wrap; margin: 0; }

.claims { margin: 8px 0 0; padding: 0; list-style: none; display: grid; gap: 8px; }
.claim__text { margin: 0; font-size: 14px; }
.claim__continues { color: #6b6676; font-size: 12px; white-space: nowrap; }
.cites { margin: 4px 0 0; padding: 0; list-style: none; font-size: 12px; }
.cites__label { color: var(--aura-muted); font-size: 11px; text-transform: uppercase; letter-spacing: 0.04em; }
.cite a { color: var(--aura-accent); text-decoration: underline; }
.cite__meta { color: var(--aura-muted); }

.block {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--aura-border);
  font-size: 13px;
}
.block--conflict { border-color: var(--aura-danger); }
.block__heading {
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
.block--conflict .block__heading { color: var(--aura-danger); }
.block ul { margin: 0; padding-left: 18px; }

.feedback { display: flex; gap: 8px; align-items: center; margin-top: 8px; }
.feedback button {
  font-size: 12px;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--aura-border);
  color: var(--aura-muted);
}
.feedback button[aria-pressed="true"] {
  border-color: var(--aura-accent);
  color: var(--aura-accent);
  font-weight: 600;
}
.feedback__note { font-size: 12px; color: var(--aura-muted); }

.suggestions { display: flex; flex-wrap: wrap; gap: 6px; }
.suggestions button {
  font-size: 13px;
  padding: 6px 10px;
  border-radius: 999px;
  border: 1px solid var(--aura-border);
  background: var(--aura-bg);
}

.status { font-size: 13px; color: var(--aura-muted); display: flex; align-items: center; gap: 8px; }
.status__dot {
  width: 8px; height: 8px; border-radius: 50%;
  background: var(--aura-accent);
  animation: aura-pulse 1.1s ease-in-out infinite;
}
@keyframes aura-pulse { 0%, 100% { opacity: 0.35; } 50% { opacity: 1; } }

.error { font-size: 13px; color: var(--aura-danger); }
.error button {
  margin-top: 6px;
  font-size: 13px;
  padding: 5px 12px;
  border-radius: 8px;
  border: 1px solid var(--aura-danger);
  color: var(--aura-danger);
}

.composer {
  display: flex;
  gap: 8px;
  align-items: flex-end;
  padding: 10px;
  border-top: 1px solid var(--aura-border);
}
.composer textarea {
  flex: 1;
  font: inherit;
  /* 16px, not 14px. Safari on iOS zooms the viewport when a text field under
     16px receives focus, and it does not zoom back out -- the host page is
     left scaled up and sideways-scrollable with the keyboard open. This is
     the only font size in the widget that is a functional requirement rather
     than a typographic choice. */
  font-size: 16px;
  resize: none;
  min-height: 40px;
  max-height: 110px;
  padding: 9px 10px;
  border-radius: 8px;
  border: 1px solid var(--aura-border);
  background: var(--aura-bg);
  color: var(--aura-fg);
}
.composer button[type="submit"] {
  padding: 9px 14px;
  border-radius: 8px;
  background: var(--aura-accent);
  color: #ffffff;
  font-weight: 600;
  font-size: 14px;
}
.composer button[disabled] { opacity: 0.55; cursor: not-allowed; }

.footer {
  padding: 8px 12px 10px;
  font-size: 11px;
  line-height: 1.45;
  color: var(--aura-muted);
  border-top: 1px solid var(--aura-border);
  background: var(--aura-surface);
}
.footer p { margin: 0 0 4px; }
.footer p:last-child { margin-bottom: 0; }

/* Screen-reader-only. Carries the live region and the "opens in a new tab"
   suffix on every external link. */
.sr {
  position: absolute;
  width: 1px; height: 1px;
  margin: -1px; padding: 0;
  overflow: hidden;
  clip: rect(0 0 0 0);
  white-space: nowrap;
  border: 0;
}

/* --- Responsive ------------------------------------------------------- */
/* Below 420px the floating panel becomes a full-bleed sheet. A 380px panel
   with 16px insets does not fit a 390px viewport, and at 320px it overflows
   the screen entirely. */
@media (max-width: 420px) {
  :host(:not([data-aura-inline="true"])) {
    right: 8px;
    left: 8px;
    bottom: 8px;
  }
  .panel {
    width: auto;
    height: min(72vh, 560px);
  }
  .launcher { width: 100%; justify-content: center; }
}

/* --- Reduced motion ---------------------------------------------------- */
@media (prefers-reduced-motion: reduce) {
  .launcher, .status__dot { transition: none; animation: none; }
  .status__dot { opacity: 0.8; }
}

/* --- High contrast ----------------------------------------------------- */
@media (forced-colors: active) {
  .panel, .block, .composer textarea { border: 1px solid CanvasText; }
  .launcher { border: 1px solid CanvasText; }
}
`}const X={offline:"errorOffline",blocked:"errorBlocked",rate_limited:"errorRateLimited",not_found:"errorConfig",unauthorised:"errorConfig",server:"errorServer",unknown:"errorUnknown"};class ee{constructor(e){this.teardowns=[],this.config=null,this.language="en",this.conversationId=null,this.open_=!1,this.busy=!1,this.destroyed=!1,this.turnCount=0,this.panel=null,this.log=null,this.live=null,this.input=null,this.launcher=null,this.returnFocusTo=null,this.options=F(e),this.widgetId=this.options.widgetId,this.api=new B(this.options.apiBaseUrl,this.widgetId),this.options.container?(this.host=document.createElement("div"),this.host.setAttribute("data-aura-inline","true"),this.options.container.append(this.host)):(this.host=document.createElement("div"),document.body.append(this.host)),this.host.setAttribute("data-aura-widget",this.widgetId),this.root=this.host.attachShadow({mode:"open"})}get isOpen(){return this.open_}get isDestroyed(){return this.destroyed}async start(){var t;try{this.config=await this.api.loadConfig()}catch(a){this.report(a),this.destroy();return}if(this.destroyed)return;this.language=this.pickLanguage(),this.paint(),((t=this.options.startOpen)!=null?t:this.config.appearance.start_open)&&this.open(),this.safely(()=>{var a,i;return(i=(a=this.options).onReady)==null?void 0:i.call(a,this.config)})}pickLanguage(){var a,i,o;const e=((i=(a=this.config)==null?void 0:a.appearance.available_languages)!=null?i:["en"]).map(g),t=this.options.language?g(this.options.language):null;return t&&e.includes(t)?t:g((o=this.config)==null?void 0:o.appearance.default_language)}on(e,t,a,i){e.addEventListener(t,a,i),this.teardowns.push(()=>e.removeEventListener(t,a,i))}safely(e){try{e()}catch{}}report(e){if(this.options.onError){this.safely(()=>{var t,a;return(a=(t=this.options).onError)==null?void 0:a.call(t,e)});return}console.warn(`[AuraWidget] ${this.widgetId}: ${e.message}
The widget did not start. Check that the widget id is correct, that this page's origin is on the widget's allowed-origins list, and that your Content-Security-Policy permits connect-src to the AUra API.`)}destroy(){if(!this.destroyed){this.destroyed=!0,this.api.destroy();for(const e of this.teardowns.splice(0))try{e()}catch{}this.root.replaceChildren(),this.host.remove(),this.panel=this.log=this.live=null,this.input=null,this.launcher=null}}paint(){var a;const e=this.config.appearance;this.host.setAttribute("data-aura-position",e.position),this.host.setAttribute("data-aura-theme",e.theme);const t=document.createElement("style");t.textContent=V((a=N(e.accent_colour))!=null?a:Q),this.launcher=this.buildLauncher(),this.live=r("div","sr"),this.live.setAttribute("role","status"),this.live.setAttribute("aria-live","polite"),this.root.append(t,this.launcher,this.live)}buildLauncher(){const e=this.config.appearance,t=r("button","launcher");t.type="button",t.lang=y(this.language);const a=A(e.launcher_icon_url);if(a){const i=r("img","launcher__icon");i.src=a,i.alt="",t.append(i)}return t.append(r("span",void 0,e.launcher_label||l(this.language,"launcher"))),t.setAttribute("aria-expanded","false"),this.on(t,"click",()=>this.toggle()),t}open(){var t,a;if(this.destroyed||this.open_||!this.config)return;this.open_=!0;const e=(t=this.root.activeElement)!=null?t:document.activeElement;this.returnFocusTo=e&&e!==document.body&&e!==document.documentElement?e:null,this.panel=this.buildPanel(),this.launcher.setAttribute("aria-expanded","true"),this.launcher.setAttribute("aria-label",l(this.language,"launcherOpen")),this.root.append(this.panel),(a=this.input)==null||a.focus()}close(){var t,a,i;if(!this.open_)return;this.open_=!1,(t=this.panel)==null||t.remove(),this.panel=null,this.log=null,this.input=null,this.launcher&&(this.launcher.setAttribute("aria-expanded","false"),this.launcher.removeAttribute("aria-label"));const e=(a=this.returnFocusTo)!=null?a:this.launcher;e instanceof HTMLElement&&e.isConnected?e.focus():(i=this.launcher)==null||i.focus()}toggle(){this.open_?this.close():this.open()}setLanguage(e){var i,o;const t=S(e),a=((o=(i=this.config)==null?void 0:i.appearance.available_languages)!=null?o:[]).map(g);return!t||!a.includes(t)?!1:(this.language=t,this.open_&&(this.close(),this.open()),!0)}buildPanel(){const t=this.config.appearance,a=r("div","panel");a.setAttribute("role","dialog"),a.setAttribute("aria-label",t.assistant_name||l(this.language,"panelLabel")),a.lang=y(this.language),t.show_header&&a.append(this.buildHeader()),this.log=r("div","log"),this.log.setAttribute("role","log"),a.append(this.log);{const i=r("div","msg msg--assistant");i.append(r("p","msg__text",t.welcome_message||l(this.language,"welcome"))),this.log.append(i)}return t.suggested_questions.length&&this.log.append(this.buildSuggestions()),a.append(this.buildComposer()),a.append(this.buildFooter()),this.on(a,"keydown",i=>{i.key==="Escape"&&(i.stopPropagation(),this.close())}),a}buildHeader(){const e=this.config.appearance,t=r("div","header"),a=A(e.logo_url);if(a){const o=r("img","header__logo");o.src=a,o.alt="",t.append(o)}if(t.append(r("div","header__name",e.assistant_name||l(this.language,"assistantName"))),e.available_languages.length>1){const o=r("select","header__select");o.setAttribute("aria-label",l(this.language,"languageLabel"));for(const s of e.available_languages){const u=g(s),c=r("option",void 0,u==="hi"?"हिंदी":u==="hi-latn"?"Hinglish":"English");c.value=u,u===this.language&&(c.selected=!0),o.append(c)}this.on(o,"change",()=>this.setLanguage(o.value)),t.append(o)}const i=r("button","header__close","×");return i.type="button",i.setAttribute("aria-label",l(this.language,"close")),this.on(i,"click",()=>this.close()),t.append(i),t}buildSuggestions(){const e=r("div","suggestions");e.setAttribute("role","group"),e.setAttribute("aria-label",l(this.language,"suggestionsLabel"));for(const t of this.config.appearance.suggested_questions){const a=r("button",void 0,t);a.type="button",this.on(a,"click",()=>{e.remove(),this.ask(t)}),e.append(a)}return e}buildComposer(){const e=r("form","composer"),t=r("textarea");t.rows=1,t.setAttribute("aria-label",l(this.language,"inputLabel")),t.placeholder=l(this.language,"inputPlaceholder"),t.maxLength=512,this.input=t;const a=r("button",void 0,l(this.language,"send"));return a.type="submit",this.on(t,"keydown",i=>{const o=i;o.key==="Enter"&&!o.shiftKey&&(o.preventDefault(),e.requestSubmit())}),this.on(e,"submit",i=>{i.preventDefault();const o=t.value.trim();o&&this.ask(o)}),e.append(t,a),e}buildFooter(){const e=r("div","footer");e.append(r("p",void 0,this.config.disclaimer));const t=this.config.appearance.footer_note;return t&&e.append(r("p",void 0,t)),e}announce(e){this.live&&(this.live.textContent=e)}scroll(){this.log&&(this.log.scrollTop=this.log.scrollHeight)}async ask(e){if(this.busy||this.destroyed||!this.log)return;if(this.turnCount>=this.config.max_messages){this.log.append(r("p","error",l(this.language,"limitReached"))),this.scroll();return}this.busy=!0,this.input&&(this.input.value="",this.input.disabled=!0),this.log.append(Z(e,this.language));const t=r("div","status");t.append(r("span","status__dot"),r("span",void 0,l(this.language,"thinking"))),this.log.append(t),this.announce(l(this.language,"thinking")),this.scroll();const a=`${Date.now().toString(36)}-${Math.random().toString(36).slice(2,10)}`;try{this.conversationId||(this.conversationId=await this.api.startConversation());const i=await this.api.ask(this.conversationId,e,this.language,a);if(this.destroyed||!this.log)return;t.remove();const o=J(i.assistant.content,i.assistant.response,this.language);o.append(this.buildFeedback(i.assistant.id)),this.log.append(o),this.turnCount+=1,this.announce(`${l(this.language,"newMessage")}: ${i.assistant.content}`)}catch(i){if(this.destroyed||!this.log)return;t.remove(),this.log.append(this.buildError(i,e)),this.report(i)}finally{this.busy=!1,this.input&&!this.destroyed&&(this.input.disabled=!1,this.open_&&this.root.activeElement===null&&this.input.focus()),this.scroll()}}buildError(e,t){var s;const a=r("div","error"),i=e instanceof w?e.kind:"unknown";let o=l(this.language,(s=X[i])!=null?s:"errorUnknown");if(i==="rate_limited"&&e.retryAfter&&(o=`${o} (${e.retryAfter}s)`),a.append(r("p",void 0,o)),i!=="rate_limited"&&i!=="not_found"&&i!=="unauthorised"){const u=r("button",void 0,l(this.language,"retry"));u.type="button",this.on(u,"click",()=>{a.remove(),this.ask(t)}),a.append(u)}return this.announce(o),a}buildFeedback(e){const t=r("div","feedback"),a=r("span","feedback__note"),i=(o,s)=>{const u=r("button",void 0,l(this.language,s));return u.type="button",u.setAttribute("aria-pressed","false"),this.on(u,"click",()=>{(async()=>{try{if(await this.api.sendFeedback(e,o),this.destroyed)return;u.setAttribute("aria-pressed","true");for(const c of t.querySelectorAll("button"))c!==u&&c.setAttribute("aria-pressed","false");a.textContent=l(this.language,"feedbackThanks")}catch(c){if(this.destroyed)return;a.textContent=l(this.language,"feedbackFailed"),this.report(c)}})()}),u};return t.append(i(!0,"helpful"),i(!1,"notHelpful"),a),t}}const h=new Set,k={init(n){const e=new ee(n);return h.add(e),e.start().finally(()=>{e.isDestroyed&&h.delete(e)}),{open:()=>e.open(),close:()=>e.close(),toggle:()=>e.toggle(),setLanguage:a=>e.setLanguage(a),destroy:()=>{h.delete(e),e.destroy()},get isOpen(){return e.isOpen},get widgetId(){return e.widgetId}}},destroyAll(){for(const n of h)n.destroy();h.clear()},get count(){return h.size}};function te(){if(document.currentScript instanceof HTMLScriptElement)return document.currentScript;const n=document.querySelectorAll("script[data-aura-widget]");return n.length?n[n.length-1]:null}function E(n){var a;const e=n.dataset.auraWidget;if(!e)return;const t=(a=n.dataset.auraApi)!=null?a:(()=>{try{return new URL(n.src,window.location.href).origin}catch{return window.location.origin}})();try{k.init({widgetId:e,apiBaseUrl:t,language:n.dataset.auraLanguage,container:n.dataset.auraContainer,startOpen:n.dataset.auraOpen==="true"?!0:void 0})}catch(i){console.warn("[AuraWidget] auto-initialisation failed:",i.message)}}const v=te();window.AuraWidget&&window.AuraWidget!==k?console.warn("[AuraWidget] window.AuraWidget is already defined by something else. The AUra widget has not overwritten it and did not initialise."):(window.AuraWidget=k,v&&(document.readyState==="loading"?document.addEventListener("DOMContentLoaded",()=>E(v),{once:!0}):E(v)))})();
//# sourceMappingURL=aura.js.map
