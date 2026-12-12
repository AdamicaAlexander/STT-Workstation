# STT Workstation

STT Workstation je lokálna webová aplikácia na prepis zvukových súborov pomocou `faster-whisper` na compute od Google Colab a na úpravu výsledného prepisu po jednotlivých segmentoch.

Vaša knižnica zvukových súborov, waveform cache a upravené prepisy zostávajú v lokálnom Docker volume na vašom počítači. Samotný prepis prebieha vzdialene na vašom vlastnom Google Colab účte (Free, Pro alebo Pro+), pričom Google Drive slúži ako priečinok na prenos medzi vaším počítačom a Colab VM.

## Funkcie

- Lokálny waveform prehrávač s posúvaním ťahaním, prehrávaním/pozastavením, skokom o -5s/+5s, ovládaním hlasitosti, rýchlosti prehrávania a zoomu waveformu.
- Zachováva podporované pôvodné zvukové súbory (`.wav`, `.mp3`, `.flac`, `.m4a`, `.ogg`, `.aac`, `.opus`, `.webm`) bez stratového prekódovania.
- Priame nahrávanie súborov na Google Drive a plne automatizované spúšťanie v Google Colab.
- Podpora všetkých veľkostí modelu `faster-whisper` (`large-v3-turbo`, `large-v3`, `medium`, `small`, `base`, `tiny`) naprieč rôznymi Colab runtimami.
- Podpora viacerých Google účtov s možnosťou prepínať medzi účtami alebo úrovňami predplatného Colab.
- Inline editor prepisu po jednotlivých segmentoch s počtami slov, segmentov a znakov a s exportom do `.json` (vrátane časových značiek pre segmenty aj slová) alebo `.txt`.

## Požiadavky

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (alebo Docker Engine s pluginom Compose)
- Google účet s prístupom ku Google Drive a Google Colab

## Rýchly štart

1. Naklonujte alebo stiahnite tento repozitár a otvorte terminál v priečinku projektu.

2. Zostavte a spustite kontajnery:

   ```bash
   docker compose up --build -d
   ```

3. Otvorte [http://localhost:3000](http://localhost:3000) vo svojom prehliadači.

Všetky služby sú naviazané iba na `127.0.0.1` (`3000` pre webové rozhranie, `8000` pre API a `8085` pre lokálny Google OAuth callback).

## Pripojenie Google účtu

Kliknite na **Connect Google account** v spodnej časti ľavého bočného panela, potom kliknite na **Add Google account** a prihláste sa cez Google.

Po prihlásení vás sprievodca prevedie prepojením bezplatného Google Cloud projektu pre daný účet, aby mohla aplikácia nahrávať a mazať súbory priamo cez Google Drive API v3 (bez opakovaných OAuth súhlasov a bez súboru `client_secret.json`):

1. V dialógovom okne kliknite na **Create Google Cloud project** (uistite sa, že sa Google Cloud Console otvorila pod tým istým Google účtom, do ktorého ste sa práve prihlásili), vytvorte projekt a skopírujte jeho **Project ID** (napríklad `stt-workstation-123`).
2. Vložte **Project ID** do kroku 2 v dialógovom okne.
3. Kliknite na odkaz **Enable Google Drive API** (otvorí sa priamo s predvybraným projektom), kliknite na **Enable** a v aplikácii potvrďte tlačidlom **Verify & Save**. Po overení sa zobrazí dostupné úložisko vášho Google Drive.

## Prepis a úprava zvuku

1. **Otvorenie zvukového súboru:** Kliknite na **Open file** v ľavom bočnom paneli a vyberte podporovaný zvukový súbor. Aplikácia lokálne pomocou FFmpeg extrahuje waveform peaks, takže si nahrávku môžete okamžite prehrať a skontrolovať.
2. **Nahratie na Google Drive:** Kliknite na **Upload** v hornej lište.
3. **Spustenie prepisu:** Vyberte **Runtime**, **Model** a **Language** (**Auto-detect** alebo konkrétny jazyk) a kliknite na **Transcribe**.
   - Samotný výber runtime v dropdown zozname ešte Colab VM nespustí; runtime sa spustí až po kliknutí na **Transcribe**.
   - Po sebe idúce prepisy na tom istom aktívnom runtime opätovne využívajú už načítaný model Whisper v pamäti GPU. Opakovaný prepis toho istého súboru zároveň využije zvuk už nahratý na Drive.
   - Keď skončíte a chcete aktívnu Colab VM odpojiť, kliknite na ikonu napájania v zelenom indikátore stavu runtime v hornej lište.
4. **Úprava segmentov:** Prejdite kurzorom na ľubovoľný riadok prepisu a kliknite na ikonu ceruzky, aby ste upravili jeho text. Po dokončení kliknite na **Save** alebo **Cancel**.
5. **Export:** V lište prepisu vyberte **JSON (.json)** alebo **Text (.txt)** a kliknite na **Export**.
   - Lokálne exporty vždy obsahujú vaše najnovšie úpravy. Surový výstup z Colabu sa zároveň automaticky ukladá na váš Google Drive.

## Správa dát a kontajnerov

Zastavenie aplikácie so zachovaním účtov, audio cache a prepisov:

```bash
docker compose down
```

Opätovné spustenie aplikácie bez nového zostavovania:

```bash
docker compose up -d
```

Úplné zmazanie všetkých lokálnych kontajnerov aj Docker volume `stt_data`:

```bash
docker compose down -v --remove-orphans
```

## Prehľad projektu a sprievodca súbormi

### Použité nástroje

- Frontend: Vue 3, TypeScript, Pinia na správu stavu, Vite na bundlovanie, Lucide pre ikony a Nginx na servírovanie statického buildu a proxy pre `/api/` požiadavky.
- Backend: Python 3.12, FastAPI, Uvicorn, SQLite na lokálne ukladanie dát, `cryptography` (Fernet) na šifrovanie uložených OAuth tokenov a FFmpeg / `ffprobe` na čítanie metadát zvuku a výpočet waveform peaks.
- Vzdialené úložisko a GPU výpočty: Google Drive REST API v3 na prenos súborov, Google Colab runtimy spravované cez `google-colab-cli` a `faster-whisper` (CTranslate2) na GPU rozpoznávanie reči s časovými značkami slov a segmentov.

### Štruktúra repozitára

- `docker-compose.yml`, `.env.example`, `.gitignore`, `.dockerignore`: Definícia Docker Compose pre oba lokálne kontajnery (`stt_backend` a `stt_frontend`) a perzistentný volume `stt_data`, voliteľné premenné prostredia a pravidlá ignorovania pre Git a Docker.

#### `backend/`

- `backend/Dockerfile`, `backend/requirements.txt`: Zostavuje backend kontajner s Pythonom 3.12 a FFmpeg a inštaluje Python závislosti.
- `backend/config.py`: Číta premenné prostredia, nastavuje cesty úložiska `/data` a povolené CORS origins a odvodzuje lokálny Fernet kľúč na šifrovanie tokenov.
- `backend/database.py`: Schéma a queries pre SQLite databázu prepojených Google účtov, audio úloh, segmentov prepisu a časových značiek slov vrátane prepočtu časových značiek slov po úprave segmentu.
- `backend/main.py`: FastAPI aplikácia, schémy požiadaviek a HTTP endpointy pre účty, runtimy, streamovanie zvuku, aktualizácie priebehu cez SSE, úpravu segmentov a sťahovanie prepisov.
- `backend/services/media.py`: Kopíruje otvorené zvukové súbory v pôvodnom formáte, zisťuje vzorkovaciu frekvenciu cez `ffprobe` a po častiach streamuje 8 kHz mono PCM z `ffmpeg` na predvýpočet waveform peaks.
- `backend/services/google_oauth.py`: Zabezpečuje prihlasovací pipeline Google OAuth 2.0, spúšťa lokálny callback handler na porte `8085`, ukladá a obnovuje prístupové tokeny a vytvára Drive klientov pre jednotlivé účty.
- `backend/services/gdrive_api.py`: Priamy HTTP klient pre Google Drive API v3 (`X-Goog-User-Project`) na správu priečinkov, 2 MiB chunkované obnoviteľné nahrávanie, zrušenie nahrávania, kontrolu kvóty úložiska a mazanie priečinkov.
- `backend/services/colab_runner.py`: Prideľuje a odpája Google Colab runtimy, kontroluje aktívne priradenia runtime, čaká na dostupnosť proxy novej VM, spúšťa kód na vzdialenom Jupyter kerneli a čistí HTML errory.
- `backend/services/colab_worker_script.py`: Generuje Python skript spúšťaný v Google Colab, ktorý stiahne (a uloží do cache) zvuk z Drive, načíta CUDA knižnice, udržiava aktívny `faster-whisper` model pripravený v GPU pamäti a nahrá surový výstup späť na Drive.
- `backend/services/orchestrator.py`: Vlákna na pozadí pre nahrávanie na Google Drive a prepis v Colabe spolu s publish/subscribe frontom, ktorý posiela živý priebeh cez SSE.
- `backend/services/exporter.py`: Na požiadanie formátuje segmenty prepisu zo SQLite do `.json` a časovo označených `.txt` súborov.

#### `frontend/`

- `frontend/Dockerfile`, `frontend/nginx.conf`, `frontend/.dockerignore`: Multi-stage build, ktorý pomocou Node 20 skontroluje typy a zostaví Vue aplikáciu a následne ju servíruje cez Nginx s proxy na `/api/` (maximálna veľkosť uploadu `2G` a bez bufferovania pre SSE).
- `frontend/package.json`, `frontend/package-lock.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/index.html`: Závislosti frontendu, konfigurácia TypeScriptu a Vite a HTML šablóna (vrátane fontov a inline SVG ikony karty).
- `frontend/src/main.ts`, `frontend/src/App.vue`, `frontend/src/assets/main.css`: Vstupný bod aplikácie, hlavné rozloženie pracovnej plochy, globálne CSS premenné, farebné tokeny tmavej témy a základný reset štýlov.
- `frontend/src/types/api.ts`, `frontend/src/utils/constants.ts`, `frontend/src/utils/formatters.ts`: TypeScript rozhrania pre dáta z API, zoznamy Colab runtimov, modelov Whisper a jazykov a formátovače časových kódov a veľkosti súborov.
- `frontend/src/services/api.ts`: Typované wrappery nad `fetch` a `XMLHttpRequest` pre všetky `/api/v1/*` endpointy.
- `frontend/src/stores/workstation.ts`: Pinia store koordinujúci účty, kontrolu stavu runtime, lokálne otváranie súborov, nahrávanie na Drive, SSE telemetriu prepisu, inline úpravy a ukladané používateľské nastavenia.
- `frontend/src/components/`: Hlavné komponenty rozhrania:
  - `SessionsSidebar.vue`: Zbaliteľný ľavý zoznam relácií, tlačidlo **Open file**, mazanie sessions a prepínač Google účtov.
  - `TopControlBar.vue`, `ProgressStrip.vue`: Tlačidlá **Upload** a **Transcribe** (so zrušením po nabehnutí kurzorom), výber runtime/modelu/jazyka, indikátor aktívneho runtime a progress bar cez celú šírku.
  - `WaveformDeck.vue`: High-DPI canvas waveform s časovou osou, posúvaním ťahaním, ovládacími tlačidlami prehrávania a posuvníkmi hlasitosti, rýchlosti a zoomu.
  - `TranscriptPane.vue`, `SegmentRow.vue`: Lišta so štatistikami slov/znakov, ovládanie exportu, rolovateľný zoznam segmentov a inline editor jedného segmentu.
  - `AccountModal.vue`, `ConfirmModal.vue`: Sprievodca prihlásením cez Google a nastavením Drive Project ID a znovupoužiteľné potvrdzovacie dialógové okno.
- `frontend/src/components/ui/`: Zdieľané základné UI komponenty (`BaseButton.vue`, `BaseModal.vue`, `BaseSelect.vue`, `StatusDot.vue`).
