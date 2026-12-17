# Gagarin: come funziona e come si sviluppa

## Cosa fa
1. **Analisi e segnali CFD** (`cfd-bot`): oro, WTI, Brent, argento, S&P 500, Nasdaq ed Eni (in osservazione).
2. **Esecuzione sul conto DEMO IG** (`cfdbot/ig_trade.py`, solo con `IG_TRADING=on`): apre le operazioni sui segnali, stop e target stanno sul server IG, chiusura a mercato dopo 5 giorni di borsa.
3. **Bot paper**: confronto a parità di segnali, con report mensile.
4. **Bollettino** (`cfd-briefing`) e **risposte ai comandi** su Telegram (`gagarin-listen`).

## Orari
- Sveglia Cloudflare (`cloudflare/sveglia-bot/worker.js`), con il token del titolare:
  - `cfd-bot`: minuti 1, 16, 31, 46 di ogni ora, tutti i giorni.
  - `cfd-briefing`: ogni 5 minuti nei feriali tra le 6 e le 21 UTC.
  - La stessa sveglia avvia anche Sputnik e Stella Rossa: la lista completa è in `worker.js`.
- `gagarin-listen`: ogni 5 minuti, ascolta Telegram per 4 minuti. Circa 100 run al giorno, da 4 minuti ciascuna.
- Tempi misurati (ultime 60 run con successo): `cfd-bot` circa 27 secondi, `cfd-briefing` circa 21 secondi. Il ritardo tra richiesta e avvio di `oracle.yml` è di 4 secondi in mediana, 25 al massimo.

## Fonti dei prezzi (`cfdbot/data.py`)
Ordine: Capital.com (prima, sola lettura), OANDA (inattivo: il token è vuoto), Twelve Data, Kraken, Yahoo con cache su disco.
- Ogni prezzo scrive nel log la fonte usata: `prezzi da capital (N barre, 1d)`.
- Un ripiego scrive un avviso: `fonte capital non disponibile ..., provo la successiva`.
- Decisione del titolare del 16 dicembre 2026 (vedi `GAGARIN_RESEARCH_LOG.md`): Capital è la prima fonte per i dati del registro. Un confronto con i periodi precedenti va fatto a parità di fonte.

## Invarianti (non si violano senza decisione esplicita)
1. Il conto è sempre demo: `load_config` rifiuta `IG_ENV` diverso da `demo`.
2. Nessun ripiego silenzioso: ogni fonte diversa dalla prima finisce nel log.
3. Un errore di permesso IG (403 `unauthorised.*`) non è un guasto: va nel registro una volta al giorno, non è un ERROR a ogni giro.
4. Regole di segnale, livelli, dimensione e chiusura non cambiano senza approvazione del titolare.
5. Nessuna nuova fonte o nuovo strumento senza decisione esplicita.

## Come si sviluppa
- Lavoro sul branch `claude/commodities-analysis-bot-chat-cywpjt`. Nessun merge su `main` senza un "Fallo" esplicito per quel merge.
- Test con il comando della CI: `python -m pytest -q` con la lista in `.github/workflows/cfd-bot-tests.yml`. Un file di test nuovo va aggiunto a quella lista, altrimenti la CI non lo esegue.
- Una modifica alla volta. Dopo un merge si controllano nei log le prime run: fonte dei prezzi, esito IG, nessun `Traceback`.

## Stato delle modifiche
- Su `main`: Capital prima fonte, uscita a 5 giorni, date di rilascio da FRED, probe di sola lettura su Capital.
- Solo sul branch di lavoro, da decidere:
  - `7a73d25`: prezzo recente da IG per il bot paper. Consiglio: tenerlo fermo fino al report di gennaio.
  - `d5ac62d`: la prova di sola lettura su Capital legge anche bid e offer.

## Problemi noti
- **Eni su IG**: il conto non ha il permesso per le azioni (`unauthorised.access.to.equity.exception`). Il bot lo registra una volta al giorno. Serve una decisione: abilitare il permesso lato IG oppure togliere Eni dal trading IG.
- **FRED**: `FRED_API_KEY` non è impostata, quindi l'input `eventi` di `ig-check` non funziona.
- **Twelve Data**: possibile 429 sull'oro: il bot passa alla fonte successiva.
