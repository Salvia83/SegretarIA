#!/bin/bash
# ==============================================================================
# SegretarIA - Scarico Automatico Registratore USB su macOS
# ==============================================================================

# ==============================================================================
# CONFIGURAZIONE PERSONALE (Modifica con il percorso della tua cartella Syncthing!)
# ==============================================================================
TARGET_DIR="$HOME/SyncThing/SegretarIA - Input"
LOG_FILE="$HOME/Library/Logs/segretaria_usb.log"
mkdir -p "$(dirname "$LOG_FILE")"

log_msg() {
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1" >> "$LOG_FILE"
}

# Opzionale: inserisci Token e User ID se vuoi ricevere anche l'avviso su Telegram
TELEGRAM_BOT_TOKEN="INSERISCI_QUI_IL_TUO_TOKEN"
TELEGRAM_CHAT_ID="INSERISCI_QUI_IL_TUO_USER_ID"
# ==============================================================================

sleep 2
shopt -s nullglob nocaseglob

for VOL in /Volumes/*; do
    if [ -f "$VOL/MRECSET.txt" ] || [ -d "$VOL/RECORD" ]; then
        log_msg "Rilevato registratore su: $VOL"
        mkdir -p "$TARGET_DIR"
        COUNT=0

        for AUDIO_FILE in "$VOL"/RECORD/*.mp3 "$VOL"/RECORD/*.wav "$VOL"/*.mp3 "$VOL"/*.wav; do
            if [ -f "$AUDIO_FILE" ]; then
                BASENAME=$(basename "$AUDIO_FILE")
                cp -f "$AUDIO_FILE" "$TARGET_DIR/$BASENAME"
                if [ $? -eq 0 ]; then
                    rm -f "$AUDIO_FILE"
                    COUNT=$((COUNT + 1))
                fi
            fi
        done

        # Aggiorna l'orologio interno e forza i tagli a 20 minuti (PART:2) in MRECSET.txt
        if [ -f "$VOL/MRECSET.txt" ]; then
            NOW_TIME=$(date '+%H:%M %Y/%m/%d')
            CR=$(printf '\r')
            sed -i '' "s|^TIME:.*|TIME:${NOW_TIME}${CR}|" "$VOL/MRECSET.txt"
            if grep -q "^PART:" "$VOL/MRECSET.txt"; then
                sed -i '' "s|^PART:.*|PART:2${CR}|" "$VOL/MRECSET.txt"
            else
                printf 'PART:2\r\n' >> "$VOL/MRECSET.txt"
            fi
        fi

        log_msg "Scaricati ${COUNT} file audio in ${TARGET_DIR}; tentativo espulsione di $VOL"

        sync
        sleep 1
        EJECT_OK=0
        for ATTEMPT in 1 2 3; do
            if [ ! -d "$VOL" ]; then
                EJECT_OK=1
                log_msg "Volume $VOL gia' smontato al tentativo $ATTEMPT."
                break
            fi
            OUT=$(diskutil eject "$VOL" 2>&1)
            RC=$?
            if [ $RC -eq 0 ] || [ ! -d "$VOL" ]; then
                EJECT_OK=1
                log_msg "Espulsione OK (tentativo $ATTEMPT): $OUT"
                break
            fi
            log_msg "Tentativo eject $ATTEMPT fallito (rc=$RC): $OUT"
            if [ $ATTEMPT -eq 3 ]; then
                OUT_U=$(diskutil unmount "$VOL" 2>&1)
                RC_U=$?
                if [ $RC_U -eq 0 ] || [ ! -d "$VOL" ]; then
                    EJECT_OK=1
                    log_msg "Fallback unmount OK: $OUT_U"
                    break
                fi
                log_msg "Fallback unmount fallito (rc=$RC_U): $OUT_U"
                OPEN_PROCS=$(lsof +f -- "$VOL" 2>/dev/null | head -n 15)
                if [ -n "$OPEN_PROCS" ]; then
                    log_msg "Processi che tengono occupato $VOL:\n$OPEN_PROCS"
                fi
            else
                sleep 2
            fi
        done

        if [ $EJECT_OK -eq 1 ]; then
            afplay /System/Library/Sounds/Glass.aiff &
            osascript -e "display notification \"Scaricati ${COUNT} file audio e orologio aggiornato.\" with title \"SegretarIA\" subtitle \"Puoi staccare la chiavetta USB!\""
            if [ -n "$TELEGRAM_BOT_TOKEN" ] && [ "$TELEGRAM_BOT_TOKEN" != "INSERISCI_QUI_IL_TUO_TOKEN" ]; then
                MSG="✅ Registratore USB Sincronizzato (da Mac)!%0A🎙️ File scaricati: ${COUNT}%0A🕒 Orologio aggiornato.%0A🔋 Puoi staccarla o lasciarla in carica!"
                curl -s -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
                    -d "chat_id=${TELEGRAM_CHAT_ID}" \
                    -d "text=${MSG}" >/dev/null 2>&1 &
            fi
            say "Registrazioni scaricate, puoi staccare la chiavetta"
        else
            afplay /System/Library/Sounds/Basso.aiff &
            osascript -e "display notification \"Scaricati ${COUNT} file audio, ma il disco e' ancora occupato. Espellilo dal Finder!\" with title \"SegretarIA\" subtitle \"Attenzione: espulsione fallita\""
            if [ -n "$TELEGRAM_BOT_TOKEN" ] && [ "$TELEGRAM_BOT_TOKEN" != "INSERISCI_QUI_IL_TUO_TOKEN" ]; then
                MSG="⚠️ Registratore USB (Mac): file scaricati (${COUNT}), ma espulsione fallita! Disco ancora occupato: espellilo dal Finder."
                curl -s -X POST "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/sendMessage" \
                    -d "chat_id=${TELEGRAM_CHAT_ID}" \
                    -d "text=${MSG}" >/dev/null 2>&1 &
            fi
            say "Registrazioni scaricate, ma la chiavetta è ancora occupata. Espellila dal Finder."
        fi
    fi
done
