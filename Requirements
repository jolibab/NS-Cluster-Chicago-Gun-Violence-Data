!pkill -f streamlit; pkill -f cloudflared
!streamlit run app.py --server.headless true &> /content/streamlit.log &
!nohup ./cloudflared tunnel --url http://localhost:8501 > /content/cloudflared.log 2>&1 &
import time; time.sleep(12)
!grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' /content/cloudflared.log | head -1
