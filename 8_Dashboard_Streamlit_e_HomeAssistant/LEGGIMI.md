# SegretarIA - Episodio 8: Dashboard Web Streamlit & Home Assistant

Questa cartella contiene l'interfaccia web interattiva e il ponte verso Home Assistant.

## Contenuto
1. `segretaria_dashboard.py`: Web App Streamlit (funziona su server Linux/Proxmox H24, macOS e Windows).
2. `segretaria_ha_sync.py`: Ponte REST API verso Home Assistant (invia `shopping_list` su `todo.shopping_list` e `location_triggers` su `todo.segretaria_geofence` senza duplicati).
3. `Avvia_Dashboard_Mac.command` e `Avvia_Dashboard_Windows.bat`: Launcher 1-Click per Desktop.
4. `segretaria-dashboard.service`: File unit systemd per lasciare la dashboard attiva H24 su Proxmox LXC.
5. `segretaria-ha-sync.service` e `segretaria-ha-sync.timer`: Servizio e timer systemd (ogni 2 minuti) per la sincronizzazione automatica verso Home Assistant (si attiva solo se presente `/root/.config/segretaria/ha.env`).

## Avvio Rapido (Desktop Mac / Windows)
- **macOS:** doppio clic su `Avvia_Dashboard_Mac.command` (oppure `streamlit run segretaria_dashboard.py`).
- **Windows:** doppio clic su `Avvia_Dashboard_Windows.bat`.

## Collegamento Home Assistant
1. Su Home Assistant: **Profilo → Sicurezza → Token di accesso a lungo termine → Crea token**.
2. Salva `HA_URL=http://<IP_HOME_ASSISTANT>:8123` e `HA_TOKEN=...` in `/root/.config/segretaria/ha.env` (o `.ha.env` nella root del progetto).
3. Verifica con:
   ```bash
   python3 segretaria_ha_sync.py --check
   ```
4. Su server Linux/Proxmox LXC, installa e abilita timer e servizio:
   ```bash
   cp segretaria-dashboard.service segretaria-ha-sync.service segretaria-ha-sync.timer /etc/systemd/system/
   systemctl daemon-reload
   systemctl enable --now segretaria-dashboard.service segretaria-ha-sync.timer
   ```
