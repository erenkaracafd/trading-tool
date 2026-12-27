# News sources for BIST companies

Source study M6-2 (issue #224), the basis for DEC-9. The maintainer decides.
All pages were read on 2026-12-27. This is a reading of their wording, not legal advice.

## Answer

**No candidate fits the whole use today without a further step.** The official source covers the companies
but bars keeping its content without written consent. The sources whose terms allow the use are general news
sources, and no page read shows how much BIST news they hold.

- **First choice: KAP, once MKK agrees in writing.** Companies must publish material events there. Notices
  stay, corrections come as new notices, and reading is free. Connect nothing before the answer.
- **Second choice: GDELT.** It is free and allows copying and republishing with a credit. It gives headlines
  and links, not text. Companies must be found by name.
- **If press text is wanted and can be paid for: NewsAPI.ai**, $90 a month. It is the only candidate whose
  terms name storing, AI use and one's own figures.

The maintainer decides which source (DEC-9) and whether to pay, and does this in person:

1. Ask MKK (kapdestek@mkk.com.tr, named in the [KAP API notice](https://kap.org.tr/tr/api/about/content-file/8a019492945fbe080194b26d8bed4873)): may a private person fetch notices by
   program, keep them for years, give them to an AI service that does not train on them, and publish counts?
   Through the website or the data service, at what price, and from which date?
2. If MKK points to the data service: ask Borsa İstanbul (vyk-marketing@borsaistanbul.com, on its [data
   page](https://www.borsaistanbul.com/en/data/data-dissemination)) whether a private person can sign, and what it costs today.
3. For GDELT: no account is mentioned. Credit GDELT with a link wherever its data is used.
4. For NewsAPI.ai: open an account (company or academic e-mail; an own domain counts), accept the terms, and
   test BIST coverage on the free tokens before paying.

## Comparison

"Forbidden" means without the owner's written consent or a subscription.

| Source | Fetch by program | Keep for years | Give to an AI service | Publish figures | History | Price | BIST coverage |
|---|---|---|---|---|---|---|---|
| KAP website | no heavy use | forbidden | forbidden | not mentioned | start not found | free to read | required company notices |
| KAP data service | not found | not found | not found | not found | not found | 1,500 TL a month (2021 list) | as KAP |
| GDELT | allowed | allowed | allowed | allowed, credit | files from 2015 | free | Turkish news; share not found |
| NewsAPI.ai | allowed, paid | allowed, paid | allowed, no training | allowed | from 2014, paid | $90 a month | Turkish press; share not found |
| newsdata.io | allowed | not mentioned | unclear | not mentioned | 48 hours free; paid from 6 months | free tier; from $199.99 | not found |
| Marketaux | API not named | allowed, personal copy | not mentioned | not mentioned | not found | free tier; from $29 | not confirmed |
| EODHD | allowed | allowed, private use | not mentioned | not mentioned | not found | free tier; from $19.99 | not found |
| Anadolu Agency | forbidden | forbidden | forbidden | not mentioned | not found | not found | share not found |
| Bloomberg HT | forbidden in bulk | forbidden | forbidden | not mentioned | not found | not found | share not found |
| Ekonomim | forbidden | forbidden | forbidden | not mentioned | not found | not found | share not found |
| Foreks | not mentioned | not mentioned | not mentioned | not mentioned | not found | not found | not found |

## What the choice means for the next steps

**From which day an AI model can be judged fairly.** An item counts if it is stored as it was published and
is newer than the model's training data; else the model may know what followed.

- KAP: published notices are not deleted. If MKK allows fetching old ones, judging can start right after the
  training cut-off, else on the first day of collection.
- GDELT and NewsAPI.ai: from the first day of collection. Both reach further back, but no page read says
  whether a headline stays as it was first published.
- The news record keeps `received_at`, which is late for back-filled items. A replay (M8) has to decide
  whether to trust `published_at` for them.

**How an item gets a code such as `EQUITY:XIST:THYAO`.**

- KAP: a notice belongs to the company that filed it. The data service lists companies and their securities
  by ISIN. The adapter keeps a table from these to codes; a company with several share codes needs a rule.
- GDELT: no codes. The adapter searches a hand-made list of names per code, as exact phrases in Turkish
  sources. Expect false hits; check a sample by hand.
- NewsAPI.ai: items carry "concepts" (places, topics, organisations, people). A table from concept to code
  could serve; matching of Turkish companies is not proven.

**What the first adapter (M6-3) has to know** about the news record (`trade_tool/news/`).

- `published_at` must be UTC. The KAP and GDELT pages read name no time zone: establish it first. NewsAPI.ai
  times end in "Z".
- `language` takes two letters. NewsAPI.ai sends `tur`, so the adapter converts it.
- `source_item_id`: KAP numbers its notices; NewsAPI.ai has `uri`; GDELT: not found.
- A KAP correction is a new notice, so a new item; note the link to the first in `metadata`.
- An item needs at least one code. The record holds no article text: keeping NewsAPI.ai text (allowed, not
  to be republished) needs its own store.

## Candidates

### 1. KAP website (official disclosures)

- Run by MKK ([Borsa İstanbul](https://borsaistanbul.com/sirketler/kamuyu-aydinlatma-platformu)). Required material event disclosures must be sent there, in Turkish;
  English is optional ([KAP directive](https://www.mkk.com.tr/sites/default/files/2025-12/KAP-Yonergesi-2025.pdf), Art. 20).
- Current and past notices are free on the website, viewable as HTML, Word, Excel or XML, and a mobile app
  sends alerts ([general information](https://kap.org.tr/tr/about/genel-bilgi)). A public feed: not found. The site has no [robots.txt](https://kap.org.tr/robots.txt) (HTTP 404).
- Published notices are not deleted, with legal exceptions; a correction is a second notice that refers to
  the first (directive Art. 19(4)). Corrections and updates of material events are marked (Art. 20(7)).
- Licence ([notice](https://kap.org.tr/en/icerik/Diger/copyright-and-disclaimer-notice)): without MKK's prior written consent nothing may be copied, distributed, reproduced or
  "stored for subsequent use". That bars keeping and passing on. Programs, AI, figures and personal use are
  not mentioned. The [KAP API notice](https://kap.org.tr/tr/api/about/content-file/8a019492945fbe080194b26d8bed4873) sends heavy requests to the data service instead of the site.
- Start of the archive, time precision and zone, rate limit: not found.

### 2. KAP Data Publishing Service (MKK)

- One of four KAP channels ([MKK](https://www.mkk.com.tr/en/corporate-governance-services/kap-public-disclosure-platform)). It sends notices at once to subscribing organisations: list, detail,
  attachments, companies, securities by ISIN; a subscriber can take only some companies or topics ([KAP API
  notice](https://kap.org.tr/tr/api/about/content-file/8a019492945fbe080194b26d8bed4873), listed 27 November 2024).
- First a data distribution agreement with Borsa İstanbul, then MKK authorises IP addresses and sends a key
  (same notice). Private persons: not found.
- [Fee schedule](https://www.borsaistanbul.com/files/borsa-istanbul-data-fee-schedule.pdf), valid from 1 January 2021: a monthly distribution fee for KAP data of 1,500 TL (residents
  of Turkey, persons included, VAT excluded), and no connection fee if only KAP data is taken. Today's
  price: not found.
- The terms are in the agreement, an archive file on the [data page](https://www.borsaistanbul.com/en/data/data-dissemination) that was not opened. All four licence
  questions, history and rate limit: not found.

### 3. GDELT (open data)

- Machine-translates 65 languages and updates every 15 minutes since 19 February 2015 ([launch post](https://blog.gdeltproject.org/gdelt-2-0-our-global-world-in-realtime/)).
  Turkish is in the [language list](https://data.gdeltproject.org/api/v2/guides/LOOKUP-LANGUAGES.TXT).
- [Search interface](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/) (post of June 2017, limits may have changed): exact phrase, source language and
  country, up to 250 articles a request. It returns title, link, language, country and date; article text is
  not mentioned. Date ranges reach back 3 months, though the post also says searches go back to 2017.
- Licence ([about page](https://gdeltproject.org/about.html)): the datasets are free for "unlimited and unrestricted use", may be redistributed,
  republished and mirrored in any form, and any use must cite GDELT with a link. Fetching and keeping rest
  on the use and mirroring clauses, AI and figures on redistribution and republishing.
- Limits of that reading: the use clause names academic, commercial and government use, not private use; AI
  and the search interface are not named; publishers' rights in their headlines are not mentioned.
- Own item ID, time precision and zone, corrections, Turkish outlets, rate limit: not found.

### 4. NewsAPI.ai (Event Registry)

- Press news with full text. The [sample for Turkey](https://newsapi.ai/l/turkey) is nearly all in Turkish. An item has `uri`,
  `dateTimePub`, language, source, title, body, link and concepts. Number of Turkish sources, corrections:
  not found.
- [Plans](https://newsapi.ai/plans): free 2,000 tokens once, last 30 days; $90 a month for 5,000 tokens and the archive from 2014. A
  search of 30 days costs 1 token for up to 100 articles; the archive costs 5 tokens per year searched. Rate
  limit: not found.
- Licence ([terms](https://newsapi.ai/terms), updated 7 October 2026): API use by plan (§4), free access only for evaluation and
  testing (§3). Retrieved data may be kept in one's own systems, also after cancelling (§5, §9): "These
  Terms set no retention period." A third-party AI may get it if its provider does not keep it to train its
  own models (§5). One's own work from the data is one's own (§5); the data itself may not be redistributed
  (§6). The service claims the entities and sentiment it generates (§8), so figures built on those are less
  clear.

### 5. newsdata.io

- [Pricing](https://newsdata.io/pricing): free 200 credits a day, last 48 hours, 12-hour delay, "testing & personal projects". $199.99 a
  month: 6 months of history; $349.99: 2 years.
- Licence ([terms](https://newsdata.io/terms), undated): the interface is licensed for personal or internal business use. Keeping: not
  mentioned, and use of content must stop when the licence ends. AI: sharing with third parties is at the
  user's risk, but the licence cannot be sublicensed and raw data is not licensed. Figures: not mentioned.
- Turkish coverage, item fields, rate limit: not found (documentation not read).

### 6. Marketaux

- Turkish is a supported language and country ([documentation](https://www.marketaux.com/documentation)). The [exchange page](https://www.marketaux.com/news/exchange/IST) for Istanbul showed
  US news, and [the THYAO page](https://www.marketaux.com/news/entity/THYAO.IS) was not read by program (HTTP 403), so BIST coverage is not confirmed.
- A sample item has ID, title, excerpt, link, language, time, source and company symbols with a match score.
  [Pricing](https://www.marketaux.com/pricing): free 25 requests a day, 3 articles each; from $29 a month.
- Licence ([terms](https://www.marketaux.com/tos), updated 10 January 2021): a copy of content may be downloaded for personal,
  non-commercial use; no period is given. Automated access to "the Site" is barred; the API is not named. AI
  and figures: not mentioned. History, time zone, rate limit: not found.

### 7. EODHD

- [News interface](https://eodhd.com/financial-apis/stock-market-financial-news-api): time (sample ends +00:00), title, full text, link, ticker symbols, tags and sentiment;
  no ID. Istanbul or Turkish news: not found. Free: 20 calls a day, a news request costs 5 or more; paid
  from $19.99 a month.
- Licence ([terms](https://eodhd.com/financial-apis/terms-conditions), undated): the interface is offered with a daily request quota. A non-professional user
  may "store, manipulate, and analyze the data" for private, non-commercial purposes. Passing it on or
  granting access is barred, which may reach an AI service; AI and figures are not mentioned.

### 8. Anadolu Agency

- [Legal notice](https://www.aa.com.tr/tr/p/yasal-uyari) (undated): non-subscribers may not use AA content in any way, and without a contract it
  may not be copied or passed to others. That bars fetching, keeping and AI. Figures, programs and AI by
  name are not mentioned. Price, history, item fields: not found.

### 9. Bloomberg HT

- [Terms](https://www.bloomberght.com/kullanimkosullari) (undated): without written permission no bulk collection by bots or crawlers, no processing, data
  mining or AI training (clause 8), no archiving or passing to third parties (clause 6). Figures and feeds:
  not mentioned. Price, history, item fields: not found.

### 10. Ekonomim

- [Terms](https://www.ekonomim.com/p/kullanim-kosullari) (undated): no robot or other automated tool without prior written permission (clause 10); content
  may not be copied, given to third parties or published without it (clause 12). Figures: not mentioned.
  Price, history, item fields: not found.

### 11. Foreks (ForInvest, data vendor)

- [Legal notice](https://www.foreks.com/yasal-uyari/) (undated): says nothing about programs, keeping, AI or figures. Information issued under
  the BİST name may not be republished. A news interface for a private person, price, history and item
  fields: not found.

## Dropped

- NewsAPI.org: the free plan is for development only; paid from $449 a month ([pricing](https://newsapi.org/pricing)).
- GNews: Turkish is not mentioned; free news is delayed and reaches 30 days back ([pricing](https://gnews.io/pricing)).
- Finnhub: company news is for North American companies only ([documentation](https://finnhub.io/docs/api/company-news), search excerpt).
- Borsa İstanbul website: company notices are on KAP; keeping this site's content needs written consent ([notice](https://www.borsaistanbul.com/en/copyright-and-disclaimer-notice)).
- Matriks, DHA, İHA and the newspaper Dünya: not studied.

## Not found or not read

- For every general and press source: how many stories about BIST companies it holds.
- The data distribution agreement, and whether a private person can sign it.
- Not read by program: the [MKK API portal](https://apiportal.mkk.com.tr/) (error page), Finnhub's documentation (no text), Marketaux's
  THYAO page (HTTP 403).
