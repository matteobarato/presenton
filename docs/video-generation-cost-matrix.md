# Simposio: costo esterno di 1 ora di video generato

Stima del costo delle API di terze parti (OpenRouter) per un'ora di video finito. I prezzi unitari qui sotto sono in USD (come fatturati da OpenRouter); ogni altra cifra di questo documento è in EUR con 1 USD = €0,9242 (BCE, 2026-12-11). Prezzi recuperati dal catalogo OpenRouter il 2026-12-12. Non misurato: la chiave in `.env` non è una management key, quindi l'attività per singolo modello non è leggibile. Sostituire con numeri misurati non appena è disponibile una `OPENROUTER_MANAGEMENT_KEY`.

## Prezzi unitari (modelli configurati)

| Operazione | Modello (da `.env` / codice) | Prezzo |
|---|---|---|
| LLM (outline, slide, layout, note del relatore) | `anthropic/claude-haiku-5.5` | $0,10 / 1M in, $0,50 / 1M out |
| Ricerca web (opzionale) | strumento web di OpenRouter | $0,01 / ricerca |
| Generazione immagini | `google/gemini-nano-banana-3` | $30 / 1M token immagine, circa $0,040 per immagine |
| Voce (TTS) | `google/gemini-3.8-flash-tts` | $0,50 / 1M in, $9 / 1M token audio in uscita (circa 25 tok/s) |
| Lip-sync del presentatore | `heygen/heygen-avatar-6-turbo` | $0,05 / s a 1080p (unica risoluzione usata) |
| Ritratto del presentatore | caricato dall'utente (`slide_avatar_portrait.py` non fa chiamate AI) | $0 |
| Clip video proprie, import PPTX, composizione MP4 | locale | $0 |

## Ipotesi di carico (1 ora)

- Circa 80 slide da circa 45 s ciascuna (DB locale: 44 s di narrazione media per slide, circa 15,7 caratteri/s, quindi circa 56k caratteri).
- LLM circa 680k token in ingresso e 190k in uscita per presentazione, incluso un fattore 1,3x per retry e overhead. Chiamate tracciate nel codice: query di ricerca web (opzionale), outline, struttura dei layout (saltata quando il template fissa la struttura), una chiamata di contenuto per slide, una chiamata di note del relatore per slide più una revisione di coerenza dell'intera presentazione, un piano di animazione per slide all'export e la traduzione delle note per slide quando la lingua dell'audio differisce da quella della presentazione.
- Immagini: 0 / 50% / 100% delle slide, una immagine ciascuna.
- Quota avatar: quota dei 3600 s di cui HeyGen fa il lip-sync (ogni slide con uno slot avatar).

## Matrice: costo per 1 ora di video

| # (EUR) | Modalità | LLM | Web | Immagini | TTS | Avatar | **Totale** |
|---|---|---|---|---|---|---|---|
| 1 | Video slideshow muto, senza immagini AI | 0,15 | 0 | 0 | 0 | 0 | **€0,15** |
| 2 | Video muto, immagini AI sul 50% delle slide | 0,15 | 0 | 1,46 | 0 | 0 | **€1,61** |
| 3 | Narrato, senza immagini | 0,15 | 0 | 0 | 0,76 | 0 | **€0,91** |
| 4 | Narrato, immagini 50%, ricerca web | 0,15 | 0,09 | 1,46 | 0,76 | 0 | **€2,46** |
| 5 | Narrato, immagini 100%, ricerca web | 0,15 | 0,09 | 2,93 | 0,76 | 0 | **€3,93** |
| 6 | #5 + avatar sul 30% delle slide, 1080p | 0,15 | 0,09 | 2,93 | 0,76 | 49,91 | **€53,84** |
| 7 | #5 + avatar sul 50% delle slide, 1080p (default del frontend) | 0,15 | 0,09 | 2,93 | 0,76 | 83,18 | **€87,11** |
| 8 | #5 + avatar sull'80% delle slide, 1080p | 0,15 | 0,09 | 2,93 | 0,76 | 133,09 | **€137,01** |
| 9 | #5 + avatar sul 100% delle slide, 1080p | 0,15 | 0,09 | 2,93 | 0,76 | 166,36 | **€170,29** |
| 10 | Narrato + proprie clip del presentatore (upload) | 0,15 | 0,09 | 1,46 | 0,76 | 0 | **€2,46** |

Le righe da 6 a 9 usano le quote avatar offerte nelle opzioni di creazione del frontend (`components/create/options.ts`: 10/30/50/80/100%, default 50%). La quota è la percentuale di slide il cui layout ha uno slot video segnaposto: HeyGen lavora solo su quelle slide (`slide_avatar_generation.py` salta `no_placeholder`) e fa il lip-sync dell'intera narrazione della slide. Quando un template ha meno layout video della quota richiesta, il backend aggiunge slot per il presentatore ad altre slide (`video_slot_positions`, `utils/image_target.py`), escludendo le slide dell'indice, quindi il 100% è raggiungibile su qualsiasi template.

## Prezzo massimo per 1 ora: caso atteso (solo 1080p)

Immagini su ogni slide dove applicabile, ricerca web attiva, commissione OpenRouter del 5,5%, budget di rigenerazione 1,2x su voce e avatar, Haiku 5.5 per l'LLM. In EUR (1 USD = €0,9242), IVA esclusa.

| Modalità | Prezzo massimo per ora |
|---|---|
| Solo voce (audio di narrazione, senza video) | **€1,21** |
| Video muto (slide + immagini) | **€3,35** |
| Video narrato, senza avatar | **€4,31** |
| Video narrato + avatar 10% | **€25,36** |
| Video narrato + avatar 30% | **€67,49** |
| Video narrato + avatar 50% | **€109,61** |
| Video narrato + avatar 80% | **€172,79** |
| Video narrato + avatar 100% | **€214,92** |

Solo voce = LLM per le note + margine per la ricerca web + voce (1,2x), senza immagini, avatar né rendering video (ffmpeg locale, €0).

## Prezzo massimo per 1 ora: caso pessimistico (solo 1080p)

Un unico caso peggiore fisso applicato a ogni modalità, in EUR (1 USD = €0,9242), commissione OpenRouter del 5,5% inclusa, IVA esclusa:

- LLM (Haiku 5.5): 1,0M token in ingresso e 0,25M in uscita per presentazione, tutti fatturati 3 volte (caso peggiore di retry sullo schema) = €0,62.
- Ricerca web: margine di €0,09.
- Immagini (dove applicabile): ogni slide (80), ogni immagine rigenerata una volta = €5,86.
- Voce: 32 token audio/s, fatturati 3 volte (prima passata, rifacimento completo dopo un cambio di voce/modello/lingua, retry) = €2,89.
- Avatar: 1080p a $0,05/s, l'intera quota fatturata due volte (un cambio di voce/modello/lingua segna ogni clip come obsoleta) più il 10% di clip perse (timeout, risposte perse, job fratelli annullati) = 2,1x.

| Modalità | Prezzo massimo per ora |
|---|---|
| Solo voce (audio di narrazione, senza video) | **€3,81** |
| Video muto (slide + immagini) | **€6,93** |
| Video narrato, senza avatar | **€9,99** |
| Video narrato + avatar 10% | **€46,84** |
| Video narrato + avatar 30% | **€120,56** |
| Video narrato + avatar 50% | **€194,27** |
| Video narrato + avatar 80% | **€304,84** |
| Video narrato + avatar 100% | **€378,55** |

Le due matrici qui sotto sono il caso atteso (nessun retry oltre al budget di rigenerazione 1,2x). Usare la tabella pessimistica come soglia minima di prezzo con cui non si va in perdita, e la tabella del caso atteso per un confronto sul costo tipico.

## Matrice completa (solo 1080p)

Solo righe narrate; l'avatar richiede l'audio della narrazione. Le righe mute sono nella matrice precedente.
Ogni cella: costo API grezzo / costo di base con commissione OpenRouter del 5,5% e budget di rigenerazione 1,2x su voce e avatar.

| Base (per 1 h) | Nessun avatar | Avatar 10% | Avatar 30% | Avatar 50% | Avatar 80% | Avatar 100% |
|---|---|---|---|---|---|---|
| Narrato, senza immagini, senza web | €0,91 / €1,12 | €17,54 / €22,17 | €50,81 / €64,30 | €84,08 / €106,42 | €133,99 / €169,60 | €167,26 / €211,73 |
| Narrato, immagini 50%, senza web | €2,37 / €2,65 | €19,00 / €23,72 | €52,27 / €65,84 | €85,54 / €107,96 | €135,45 / €171,15 | €168,72 / €213,26 |
| Narrato, immagini 50%, con web | €2,46 / €2,75 | €19,09 / €23,82 | €52,37 / €65,93 | €85,64 / €108,06 | €135,54 / €171,24 | €168,82 / €213,36 |
| Narrato, immagini 100%, senza web | €3,84 / €4,21 | €20,47 / €25,27 | €53,74 / €67,39 | €87,01 / €109,51 | €136,92 / €172,70 | €170,19 / €214,81 |
| Narrato, immagini 100%, con web | €3,93 / €4,31 | €20,56 / €25,36 | €53,84 / €67,49 | €87,11 / €109,61 | €137,01 / €172,79 | €170,29 / €214,92 |

Video muto (senza narrazione, senza avatar): senza immagini €0,15 / €0,16; immagini 50% €1,61 / €1,70; immagini 100% €3,08 / €3,24.
Aggiungere Sonnet 5.5 (+€2,87 a €3,42) oppure Opus 5.5 (+€5,91 a €7,02) a qualsiasi cella se usati al posto di Haiku.
Costo avatar per quota a €0,046/s: 10% €16,64, 30% €49,91, 50% €83,18, 80% €133,09, 100% €166,36.

## Modificatori

- **Livello LLM:** Sonnet 5.5 aggiunge circa €2,87 all'ora, Opus 5.5 circa €5,91. Trascurabile rispetto al costo dell'avatar.
- **Casi peggiori di retry (dal codice):**
  - Retry sullo schema LLM: fino a 3 tentativi per chiamata. Retry per rate limit: fino a 10. Una brutta esecuzione può raddoppiare la voce LLM, che su Haiku resta nell'ordine dei centesimi.
  - TTS: fino a 5 tentativi per slide, quindi il caso peggiore è alcune volte i €0,76.
  - HeyGen: i 4 tentativi POST si ripetono solo su un 429, che non crea nulla, quindi non fatturano due volte. Le vere clip pagate ma perse (circa €2,08 ciascuna per 45 s) derivano da una risposta POST persa, dal timeout di 1800 s per slide (nessuna cancellazione remota, il job continua a fatturare), da un URL di download scaduto e da un 401/402 che annulla localmente le slide sorelle mentre i loro job continuano su OpenRouter. Premere di nuovo Genera fa poi pagare una seconda volta.
  - Immagini: nessun retry nel servizio. Con la generazione parallela attiva, le immagini di tutte le slide vengono richieste insieme.
- **Rigenerazione:** ogni nuovo rendering di una slide modificata riaddebita TTS e avatar, se presente. Budget 1,2x sulle righe da 6 a 9 (circa €64,69, €104,44, €164,51, €204,25).
- **Modifiche e cambi di lingua/voce:** modificare una nota riaddebita il TTS di quella slide e, poiché l'hash della nota cambia, anche la sua clip HeyGen. Cambiare la voce o il modello TTS rifà l'audio di ogni slide e segna come obsoleta ogni clip avatar. Una nuova lingua riaddebita il TTS (circa €0,74), le chiamate LLM di traduzione e l'avatar per le stesse slide. Modificare l'HTML di una slide ripianifica la sua animazione (LLM).
- **Commissione della piattaforma OpenRouter:** 5,5% sugli acquisti di credito con carta (minimo €0,74 per acquisto), più alta su altri piani, applicata in aggiunta ai crediti. I prezzi escludono anche IVA. Con il 5,5%: riga 6 €56,79, riga 7 €91,89, riga 8 €144,55, riga 9 €179,66.
- **Cambio di voce, modello o lingua:** riaddebita ogni clip avatar, non il 20% di esse: +€83,18 al 50%, +€166,36 al 100% (più la commissione), perché qualsiasi rigenerazione dell'audio segna la clip come obsoleta anche se il testo è identico. Quotarlo come voce separata invece di nasconderlo nel fattore 1,2x.
- **Prezzo al cliente:** applicare il proprio margine sopra la commissione e il fattore di rigenerazione. Riga 9: €170,29 x 1,2 x 1,055 = circa €216 prima del margine; riga 7: circa €110.

## Cosa determina il prezzo

Il lip-sync dell'avatar è il 93-98% del costo a queste quote. Tutto il resto, LLM, immagini e voce
insieme, vale da €0,15 a €3,93 all'ora. Prezzare un livello "con presentatore" per minuto di avatar è la leva principale;
il resto può essere incluso nel pacchetto. Il costo grezzo è €2,77 al minuto, circa €2,93 con la commissione OpenRouter e circa €3,51
con 1,2x di nuovi rendering. Misurare i minuti che HeyGen fattura davvero (la narrazione sulle slide con slot) e contare ogni
versione linguistica e ogni nuovo rendering come nuovi minuti di avatar, oppure limitare quelli gratuiti. Il codice fissa 1080p
(`RESOLUTION` in `heygen_lipsync.py`); gli altri modelli HeyGen costano di più, non di meno (Avatar 6 a 1080p €5,55/min, Avatar IV €2,77/min).

## Non ancora verificato

- I conteggi di token per chiamata LLM sono ipotizzati (l'elenco delle chiamate è tracciato dal codice). Su queste chiamate non è impostato alcun `max_tokens`, quindi la dimensione reale dell'output dipende dal modello. L'effetto sui totali è inferiore a €0,92 su Haiku.
- Sensibilità: TTS a 32 token/s invece di 25 dà €0,96 (+€0,20). I token per immagine di Nano Banana 3 non sono pubblicati (assunti 1290, con 1120 si avrebbero €0,031 per immagine). Nano Banana Pro costerebbe circa €0,12 per immagine (+€7,02 su 80 immagini). Ogni slide ha circa 0,8 s di padding, quindi la narrazione reale è circa l'1,8% sotto i 3600 s.
- Ricerca web: con `LLM=openrouter` la ricerca nativa del modello non è disponibile (`utils/web_search.py`); la ricerca funziona solo tramite un provider esterno (Tavily, Exa, Brave, Serper o SearXNG) se ne è configurato uno. I €0,092 sono un margine prudenziale, e il valore reale è tra €0 e €0,092.
- Le righe immagini (0 / 50% / 100%) sono una scelta di modellazione. L'interfaccia offre auto / nessuna / 3 / 5 / 8 immagini, quindi "8" equivale a circa 15 immagini (circa €0,55). L'effetto in euro è piccolo.
- Il volume LLM potrebbe essere 0,8-1,0M token in ingresso; su Haiku aggiunge €0,028-€0,037, ma il modificatore Opus diventa circa +€7,02 e Sonnet circa +€3,42.
- Il costo misurato non richiede una management key: OpenRouter restituisce `usage.cost` a ogni completamento e `/api/v1/generation?id=` funziona con una chiave normale. Registrare quel valore per ogni operazione sostituirebbe la stima 1,2x con numeri reali.
- Non verificato: embedding di Mem0, prezzi dei provider di ricerca web oltre ai €0,009 per ricerca indicati da OpenRouter, e gli altri provider di immagini selezionabili (DALL-E 3, GPT-Image, ecc.) che cambierebbero la voce immagini.
- Spesa misurata per singolo modello (richiede una management key). La spesa totale della chiave nel tempo è €106,02, ben sopra quanto spiega il DB locale (circa €16,64), quindi lo spreco da test e retry è reale e non è nella tabella.
