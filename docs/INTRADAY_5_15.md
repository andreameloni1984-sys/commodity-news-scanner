# INTRADAY 5–15

Motore che analizza 12 strumenti (oro, WTI, rame, Brent, NASDAQ 100, S&P 500, DAX 40,
EUR/USD, GBP/USD, USD/JPY, BTC, ETH), assegna un punteggio 0–100 e propone al massimo
3 opportunità al giorno, LONG o SHORT, con ingresso, Stop Loss, TP1 e TP2 già calcolati.
È pensato per operare **a mano, in conto demo**: non invia ordini.

## Comandi

```bash
python -m intraday515 scan -v                 # scansione ora (aggiungi --telegram per l'avviso)
python -m intraday515 backtest --csv bt.csv   # backtest sugli ultimi 60 giorni
python -m intraday515 apri xauusd LONG        # registra un'operazione presa
python -m intraday515 chiudi xauusd 1.5       # registra l'esito in R
python -m intraday515 stato                   # limiti del giorno
python -m intraday515 --config mio.json scan  # costi, valore punto, capitale del tuo broker
```

`intraday515/config.example.json` mostra il formato. I valori lì dentro sono **esempi**:
spread, commissioni e valore punto vanno presi dal proprio broker. Senza valore punto il
segnale non indica la quantità, invece di indicarne una sbagliata.

## Regole implementate

| Fase | Regola |
|---|---|
| Direzione (15m) | EMA 20 > EMA 50 → solo LONG; EMA 20 < EMA 50 → solo SHORT |
| Configurazione (5m) | prezzo sopra/sotto VWAP di sessione, EMA 9 vs EMA 21, RSI 52–68 / 32–48 |
| Ritracciamento | nelle ultime 6 candele 5m il prezzo tocca EMA 9, EMA 21 o VWAP (tolleranza 0,25 ATR) |
| Conferma | candela 5m chiusa nella direzione del trend, chiusura oltre EMA 21 |
| Ingresso (1m) | ordine stop oltre massimo/minimo della candela di conferma (+0,02 ATR), valido 5 minuti; se il prezzo è già andato oltre di 0,3 ATR il segnale viene scartato (non si insegue) |
| Stop | E ∓ 1,2·ATR(14, 5m), spostato oltre l'estremo del ritracciamento se serve; scartato se supera 2 ATR |
| Target | TP1 = E ± 1,5R, TP2 = E ± 2R (esempio del documento: 2650 / 2644 / 2659 / 2662, verificato nei test) |
| Uscita a tempo | 15 minuti |

Filtri che escludono uno strumento: costi oltre il 15% del profitto a TP1, spread oltre il
25% dell'ATR 5m, ATR troppo basso (in % del prezzo e rispetto alla sua mediana), volume
recente troppo basso dove il volume è reale, dati fermi (mercato chiuso), notizie ad alto
impatto ±15 minuti (calendario faireconomy; per il petrolio anche le scorte EIA).

Correlazione: WTI/Brent, NASDAQ/S&P e BTC/ETH sono gruppi. Viene proposto solo il migliore
del gruppo, e non si apre un secondo strumento dello stesso gruppo nella stessa direzione.

Punteggio: trend 15m 20, EMA 15, VWAP 15, RSI 10, ATR 15, pattern 15, costi 10.
<65 nessun segnale, 65–74 osservazione, 75–84 valido, 85+ prioritario. Un segnale richiede
**tutte** le regole soddisfatte **e** punteggio ≥ 75: il punteggio ordina, non sostituisce le regole.

Capitale: rischio 0,25% per operazione, max 3 operazioni al giorno, stop dopo 2 perdite
consecutive o a −0,75%, una posizione alla volta. Q = Capitale × Rischio% / (Distanza SL × Valore punto).

## Note sui dati

* Fonte Yahoo Finance: futures (GC, CL, HG, BZ, NQ, ES), indice DAX, cambi, cripto.
  Sono proxy del CFD: i prezzi del broker possono differire di alcuni punti, quindi i
  livelli vanno ricalcolati sul grafico del broker se la differenza è rilevante.
* La VWAP è di sessione (CME 18:00 New York; DAX giornata di Francoforte; cripto 00:00 UTC).
  Su forex e DAX il volume Yahoo non è affidabile: la VWAP è «a tempo» (ogni candela pesa
  uguale), quindi è una media di sessione, non il prezzo medio ponderato del mercato.

## Primo backtest (17/12/2026, ultimi 60 giorni di candele 5m/15m)

Costi stimati inclusi (spread + slippage 0,05 ATR per lato), ingresso sulla candela 5m
successiva alla conferma, stop prima del target se entrambi toccati nella stessa candela,
**senza** filtro notizie (manca lo storico del calendario).

| | Operazioni | Vincenti | Aspettativa | Profit factor |
|---|---|---|---|---|
| Tutti i segnali (nessun limite) | 3.834 | 41% | −0,13 R | 0,64 |
| Con i limiti di portafoglio (3/giorno, 1 alla volta, stop giornaliero) | 180 | 37% | −0,23 R | 0,43 |
| Lordo, senza costi | 3.834 | — | −0,01 R | — |

L'80% delle operazioni esce per il limite dei 15 minuti, prima di stop o target: in 15
minuti il prezzo raramente percorre 1,5R (≈ 1,8 ATR 5m). Al lordo dei costi il risultato
è quasi zero, quindi in questa forma **non c'è vantaggio misurabile** e i costi lo rendono
negativo. Nessuna famiglia ha aspettativa positiva, nemmeno sopra 85 punti. EUR/USD è l'unico
positivo (+0,14 R su 83 operazioni): troppo poche per contare.

Sensibilità (non ottimizzazione): durata 30 min −0,12 R; 60 min −0,11 R; 60 min e soglia 85
−0,10 R; TP 1R/1,5R −0,12 R. Tutte negative.

Conclusione: le regole sono implementate come descritte e il motore funziona, ma **non vanno
usate nemmeno in demo come se fossero validate**. La demo serve a raccogliere operazioni vere
(con spread e riempimenti reali) e a confrontarle con il backtest. Prima di cambiare regole
conviene definire l'ipotesi e verificarla su dati non usati per sceglierla, per non adattare
il sistema al passato.

Strategia sperimentale, non consulenza finanziaria. Il trading con leva può causare perdite
superiori al previsto.
