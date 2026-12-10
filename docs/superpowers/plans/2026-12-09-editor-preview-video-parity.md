# Parità visiva tra editor, anteprima e video

## Obiettivo

Editor, anteprima ed export usano la stessa impaginazione a 1280 × 720, gli stessi font e asset e gli stessi perni di animazione. Il pannello MP4 permette di provare la slide selezionata e riproduce il risultato del job che l'utente ha avviato. La prova segue le opzioni MP4 per audio, avatar, transizioni e sottotitoli. Se una risorsa o un effetto richiesto fallisce, l'app indica il problema e consente di riprovare.

## Riscontri prima delle modifiche

Sulla base `6d0999c0` con la correzione dei container, 414 layout su 14 template producevano HTML su entrambi i percorsi. In 396 casi differiva l'HTML normale e in 414 quello con annotazioni per l'animazione. Il confronto del markup misura le divergenze tra le implementazioni.

- Una card larga 566,86 px con padding laterali da 27,2 e 27 px richiede 512,66 px di larghezza per il figlio nel flusso. Il primo export poteva lasciare il testo su una sola riga.
- Il frontend applicava tinta delle immagini, opacità di testo e vettori e ombra dei vettori. L'export ometteva questi effetti. Il confronto dei template li rimuoveva prima della verifica.
- Un gruppo di prova senza dimensioni esplicite aveva perno `125px 90px` nella preview e `0px 0px` nell'export.
- Con Arial di sistema, il video animato mandava a capo parole diverse. Con lo stesso file Lato nei tre percorsi, le quattro righe coincidevano.
- La cache video ometteva il contenuto visivo e il player rileggeva il primo video della lingua anche quando il job aveva restituito un altro preset.

## Modifiche approvate

1. Conservare la correzione dei container e salvare le slide di regressione per impaginazione, effetti e animazioni.
2. Condividere il renderer TypeScript fra Vue e Next.js e le regole per i grafici, i temi e la classificazione delle slide. Conservare gli identificatori di editing, i piani salvati, i livelli dell'avatar e l'isolamento delle slide Smart. Aggiornare le build locali e Docker.
3. Caricare gli stessi font e asset. Usare Liberation Sans per Arial di sistema, e il file originale se fornito. Attendere font, immagini e grafici prima della cattura. Acquisire la scena statica nel browser e scalare i fotogrammi alla risoluzione richiesta.
4. Attendere il salvataggio prima del job. Usare la stessa versione salvata di slide, tema, asset, font, animazioni, media, sottotitoli e opzioni per il rendering e per la cache. Pubblicare il nuovo file a job riuscito e conservare il precedente in caso di errore.
5. Aggiungere la prova asincrona della slide selezionata con la pipeline finale, comprese le dissolvenze ai bordi e la continuità dell'avatar. Se manca l'audio, applicare le opzioni MP4 e generare solo la narrazione necessaria. Riutilizzare l'intervallo di un MP4 completo corrispondente. Mantenere i clip fuori dall'elenco degli export completi e rimuoverli con la presentazione.
6. Segnalare le risorse mancanti e gli effetti richiesti che falliscono. Le slide intenzionalmente statiche, vuote o senza narrazione seguono le normali opzioni di export.

## Criteri di accettazione

- Confrontare i fotogrammi decodificati di prova singola ed export completo a 24 e 30 fps. Includere avvio, metà e fine animazione, prima e ultima slide, dissolvenze, avatar con livelli sovrapposti, sottotitoli impressi e selezionabili.
- Verificare che parole a fine riga, posizioni, ritagli e livelli coincidano. Ammettere variazioni di colore ai bordi dovute alla compressione.
- Verificare il riuso e l'invalidazione della cache dopo modifiche visive, il fallimento di un salvataggio e il risultato di due preset terminati in ordine inverso.
- Eseguire i test di tutti i template e prove video reali a 720p, 1080p e 1440p su Template V2, Smart e deck misti. Registrare comandi, confronti e limiti in questo documento.

## Implementazione e verifiche

- Vue e Next.js consumano il renderer in `servers/nextjs/shared/slide-renderer`. L'export usa gli stessi effetti Template V2 e perni dell'editor. Le slide Smart usano la stessa configurazione DOMPurify dentro un iframe isolato. I font di sistema Arial usano i file Liberation Sans inclusi, salvo un font Arial fornito dalla presentazione. Lo stesso vale per i font Office senza file usati da una slide (tipico delle importazioni PPTX): Calibri usa Carlito, Cambria usa Caladea, Times New Roman usa Liberation Serif, Courier New usa Liberation Mono ed Helvetica usa Liberation Sans, tutti con metriche compatibili. Senza questi file Calibri veniva sostituito dal font predefinito di ciascun browser: l'editor dell'utente usava Carlito di sistema e il container di export un sans più largo, con a capo diversi (deck GEFOS_Silvia, slide 33). Un font senza file e senza sostituto ricade su Arial (cioè Liberation Sans inclusa) sia nel renderer sia nell'editor inline, non sul font predefinito del browser.
- FastAPI invia la fotografia salvata al renderer. La chiave comprende composizione, piani di animazione, opzioni, media e impronte degli asset locali. I file locali risolti vengono copiati prima della cattura e condivisi dalle composizioni del job. Gli SVG colorati locali vengono materializzati al momento della compilazione. Le slide con composizione usano la cattura diretta, anche nei video statici.
- La prova comunica l'ID stabile tramite `POST /api/v1/ppt/presentation/{id}/video-preview/{slide_id}/async`. Il job restituisce `data.video` e la finestra `data.preview`. Il player usa quei dati. Una prova calcola gli intervalli in fotogrammi, include le slide adiacenti necessarie, ritaglia dopo le sovrapposizioni e riallinea il WebVTT. Il controllo HTTP rifiuta slide estranee alla presentazione.

### Comandi riproducibili

Usare un checkout con le dipendenze di frontend, FastAPI e HyperFrames installate secondo la configurazione del progetto. Per i rendering effettivi impostare `HYPERFRAMES_BROWSER_PATH` sul Chromium locale e rendere disponibili FFmpeg e FFprobe.

```bash
cd frontend
npm run test:golden
npm exec -- vitest run tests/unit/render tests/unit/editor/useSlideMutations.test.ts tests/unit/create/ExportStep.test.ts
npm exec -- vite build --outDir /tmp/presenton-parity-frontend
```

```bash
cd servers/fastapi
.venv/bin/python -m pytest -q tests/unit/test_presentation_video_service.py tests/unit/test_hyperframes_composition.py tests/integration/test_presentation_video_endpoint_http.py
```

```bash
# Dalla radice del repository
probe_dir="$(mktemp -d /tmp/presenton-video-parity.XXXXXX)"
export HYPERFRAMES_BROWSER_PATH=/percorso/al/chromium
export PRESENTATION_VIDEO_ANIMATION_WORKERS=1
node scripts/video-parity/fixture.mjs "$probe_dir"
PYTHONPATH=servers/fastapi servers/fastapi/.venv/bin/python scripts/video-parity/render.py "$probe_dir"
```

### Fotogrammi e risultati

Il confronto HTML copre 414 layout e controlla i casi mirati di opacità, ombra, tinta e perno. Il test esistente del renderer Next.js verifica la larghezza della card di 512,66 px, la larghezza esplicita e il figlio con posizione assoluta.

La prova video usa una card Template V2 con Arial, un avatar di prova, una slide Smart e una dissolvenza. A 720p e 24 fps usa sottotitoli impressi, a 1080p e 30 fps usa sottotitoli selezionabili e a 1440p e 24 fps usa un video senza sottotitoli. Il comando produce `preview.png`, poi `static-card.png`, `animated-card.png`, `static-smart.png` e `animated-smart.png` per ogni risoluzione. I file `full-N.png` e `preview-N.png` documentano gli stessi punti temporali della prova e dell'export completo, inclusa la transizione. I controlli misurano il testo nella card, la visibilità dell'elemento adiacente e la differenza di colore dovuta alla codifica.

### Limiti da considerare in revisione

- Il confronto su tutti i layout è sull'HTML. Le verifiche sui fotogrammi coprono la presentazione di prova e i casi FFmpeg dei test del servizio.
- Gli asset serviti da URL esterni modificabili dipendono dalla risposta dell'origine. L'impronta e la copia per il job coprono gli asset locali risolti e le icone materializzate.
- Le presentazioni legacy prive di una composizione HTML supportata passano dal renderer PDF. La verifica pixel per pixel tra browser diversi risente delle differenze di rasterizzazione, oltre alla compressione MP4.

### Esito delle suite

- FastAPI. 107 test superati nelle suite del servizio video, della composizione HyperFrames e degli endpoint HTTP.
- Renderer. 16 verifiche golden per il confronto dei template, più 21 test Next.js per HTML, layout e target di animazione.
- Frontend. 89 test mirati di rendering, salvataggio e wizard e 15 test del pannello export superati. Il bundle Vite e la build di produzione Next.js sono riusciti.
- Endpoint effettivo. Il server Next.js compilato ha restituito una composizione con l'icona SVG materializzata, l'opacità del testo e la slide Smart in iframe sandbox, rispettando la precedenza del contenuto Smart in una presentazione mista.
- Controllo TypeScript del frontend. Restano errori nei tipi dei controlli immagine, in `useDeckAnimationRun` e nei tipi DOM dei test Playwright. Il bundle Vite è stato verificato separatamente.
- Suite frontend completa. 2.160 test superati e sette errori nelle fixture della navigazione `AppShell` e della selezione iniziale `StartChooser`. I test di `ExportOptions` passano con il contratto del risultato del job.
