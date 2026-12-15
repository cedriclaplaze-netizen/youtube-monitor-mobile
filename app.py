import json
import datetime
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

st.set_page_config(page_title="YT Monitor Mobile", page_icon="📈", layout="centered")

st.markdown(
    """
    <style>
    .stMetric { background-color: #161B22; padding: 12px; border-radius: 10px; border: 1px solid #30363D; }
    .promo-card { background-color: #161B22; padding: 14px; border-radius: 10px; border-left: 4px solid #58A6FF; margin-bottom: 10px; }
    </style>
    """,
    unsafe_allow_html=True,
)

TRADUCTION_SOURCES = {
    "YT_RELATED": "Suggestions YouTube",
    "RELATED_VIDEO": "Suggestions YouTube",
    "SUBSCRIBER": "Accueil & Abonnements",
    "YT_SEARCH": "Recherche YouTube",
    "EXT_URL": "Sources externes (TikTok...)",
    "PLAYLIST": "Playlists",
    "YT_CHANNEL": "Page de la chaîne",
    "SHORTS": "Flux Shorts",
    "NO_LINK_OTHER": "Direct / Inconnue",
    "NOTIFICATION": "Notifications",
    "END_SCREEN": "Écrans de fin",
    "ADVERTISING": "Publicité YouTube",
}


@st.cache_resource
def obtenir_services():
    token_info = json.loads(st.secrets["YOUTUBE_TOKEN_JSON"])
    creds = Credentials.from_authorized_user_info(token_info)
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)
    return youtube, analytics


@st.cache_data(ttl=300)
def charger_donnees_temps_reel():
    youtube, analytics = obtenir_services()
    aujourd_hui = datetime.date.today()
    il_y_a_365j = aujourd_hui - datetime.timedelta(days=365)
    il_y_a_30j = aujourd_hui - datetime.timedelta(days=30)
    il_y_a_28j = aujourd_hui - datetime.timedelta(days=28)

    # 1. Chaîne
    ch_res = youtube.channels().list(part="snippet,statistics", mine=True).execute()
    stats = ch_res["items"][0]["statistics"]
    nom_chaine = ch_res["items"][0]["snippet"]["title"]
    abonnes = int(stats.get("subscriberCount", 0))

    # 2. Heures globales et VOD sur 365j (avec repli automatique si filtre non supporté)
    an_total = (
        analytics.reports()
        .query(
            ids="channel==MINE",
            startDate=il_y_a_365j.isoformat(),
            endDate=aujourd_hui.isoformat(),
            metrics="estimatedMinutesWatched",
        )
        .execute()
    )
    heures_total = round(an_total.get("rows", [[0]])[0][0] / 60, 2)

    try:
        an_vod = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=il_y_a_365j.isoformat(),
                endDate=aujourd_hui.isoformat(),
                metrics="estimatedMinutesWatched",
                filters="creatorContentType==VIDEO_ON_DEMAND",
            )
            .execute()
        )
        heures_vod = round(an_vod.get("rows", [[0]])[0][0] / 60, 2)
    except Exception:
        heures_vod = heures_total

    # 3. Heures Publicité sur 365j
    an_pub = (
        analytics.reports()
        .query(
            ids="channel==MINE",
            startDate=il_y_a_365j.isoformat(),
            endDate=aujourd_hui.isoformat(),
            dimensions="insightTrafficSourceType",
            metrics="estimatedMinutesWatched",
        )
        .execute()
    )
    dict_pub = {r[0]: r[1] for r in an_pub.get("rows", [])}
    heures_pub = round(dict_pub.get("ADVERTISING", 0) / 60, 2)
    heures_org = max(round(heures_vod - heures_pub, 2), 0.0)

    # 4. Courbe 30 derniers jours
    try:
        res_30j = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=il_y_a_30j.isoformat(),
                endDate=aujourd_hui.isoformat(),
                dimensions="day",
                metrics="estimatedMinutesWatched",
                filters="creatorContentType==VIDEO_ON_DEMAND",
                sort="day",
            )
            .execute()
        )
    except Exception:
        res_30j = (
            analytics.reports()
            .query(
                ids="channel==MINE",
                startDate=il_y_a_30j.isoformat(),
                endDate=aujourd_hui.isoformat(),
                dimensions="day",
                metrics="estimatedMinutesWatched",
                sort="day",
            )
            .execute()
        )

    df_30j = pd.DataFrame(res_30j.get("rows", []), columns=["date", "minutes"])
    if not df_30j.empty:
        df_30j["heures"] = (df_30j["minutes"] / 60).round(2)
        df_30j["tendance"] = df_30j["heures"].rolling(7, min_periods=1).mean().round(2)

    # 5. Sources de trafic (28j)
    src_res = (
        analytics.reports()
        .query(
            ids="channel==MINE",
            startDate=il_y_a_28j.isoformat(),
            endDate=aujourd_hui.isoformat(),
            dimensions="insightTrafficSourceType",
            metrics="estimatedMinutesWatched",
            sort="-estimatedMinutesWatched",
        )
        .execute()
    )
    df_src = pd.DataFrame(
        [
            {"Source": TRADUCTION_SOURCES.get(r[0], r[0]), "Heures": round(r[1] / 60, 1)}
            for r in src_res.get("rows", [])[:6]
        ]
    )

    # 6. Top 15 vidéos (28j)
    top_res = (
        analytics.reports()
        .query(
            ids="channel==MINE",
            startDate=il_y_a_28j.isoformat(),
            endDate=aujourd_hui.isoformat(),
            dimensions="video",
            metrics="estimatedMinutesWatched,views,averageViewDuration,subscribersGained",
            sort="-estimatedMinutesWatched",
            maxResults=15,
        )
        .execute()
    )
    rows_vid = top_res.get("rows", [])
    df_vid = pd.DataFrame()
    if rows_vid:
        ids = [r[0] for r in rows_vid]
        meta = youtube.videos().list(part="snippet", id=",".join(ids)).execute()
        titres = {i["id"]: i["snippet"]["title"] for i in meta.get("items", [])}
        liste = []
        for vid_id, mins, vues, duree, abos in rows_vid:
            taux_abo = round((abos / vues * 100), 2) if vues > 0 else 0.0
            liste.append(
                {
                    "Titre": titres.get(vid_id, vid_id),
                    "Heures": round(mins / 60, 1),
                    "Vues": int(vues),
                    "Écoute (min)": round(duree / 60, 2),
                    "Abos": int(abos),
                    "Conv (%)": taux_abo,
                }
            )
        df_vid = pd.DataFrame(liste)

    return {
        "chaine": nom_chaine,
        "abonnes": abonnes,
        "heures_org": heures_org,
        "heures_pub": heures_pub,
        "df_30j": df_30j,
        "df_src": df_src,
        "df_vid": df_vid,
    }


col_t1, col_t2 = st.columns([3, 1])
with col_t1:
    st.markdown("### 📈 Moniteur YouTube Live")
with col_t2:
    if st.button("🔄 Rafraîchir", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

data = charger_donnees_temps_reel()
st.caption(f"Chaîne : **{data['chaine']}** • Données en direct")

tab1, tab2 = st.tabs(["📊 Monétisation", "🚀 Pilote Promo"])

with tab1:
    ratio_org = (
        data["heures_org"] / (data["heures_org"] + data["heures_pub"])
        if (data["heures_org"] + data["heures_pub"]) > 0
        else 1.0
    )
    rythme_org = round(data["df_30j"]["heures"].mean() * ratio_org, 2) if not data["df_30j"].empty else 0.0

    c1, c2 = st.columns(2)
    c1.metric("Abonnés", f"{data['abonnes']:,}".replace(",", " "))
    c2.metric("Rythme organique", f"{rythme_org:.2f} h/j")

    c3, c4 = st.columns(2)
    c3.metric("Heures éligibles (365j)", f"{data['heures_org']:.1f} h")
    c4.metric("Heures Pub (exclues)", f"{data['heures_pub']:.1f} h")

    st.divider()
    prog_3000 = min(data["heures_org"] / 3000, 1.0)
    st.write(f"**Palier 1 (3 000 h)** — {prog_3000*100:.1f}% ({data['heures_org']:.0f} / 3 000 h)")
    st.progress(prog_3000)
    restant = max(3000 - data["heures_org"], 0)
    if rythme_org > 0 and restant > 0:
        date_cible = datetime.date.today() + datetime.timedelta(days=int(restant / rythme_org))
        st.caption(f"Reste **{restant:.0f} h** • Estimation : **{date_cible.strftime('%d/%m/%Y')}**")

    if not data["df_30j"].empty:
        st.subheader("📈 Heures / jour (30j)")
        fig = go.Figure()
        fig.add_trace(go.Bar(x=data["df_30j"]["date"], y=data["df_30j"]["heures"], marker_color="#238636", name="Jour"))
        fig.add_trace(go.Scatter(x=data["df_30j"]["date"], y=data["df_30j"]["tendance"], line=dict(color="#58A6FF", width=3), name="7j"))
        fig.update_layout(
            template="plotly_dark",
            height=260,
            margin=dict(l=5, r=5, t=10, b=5),
            xaxis=dict(tickformat="%d %b"),
            showlegend=False,
        )
        st.plotly_chart(fig, use_container_width=True)

    if not data["df_src"].empty:
        st.subheader("🧭 Sources de trafic (28j)")
        df_s = data["df_src"].sort_values("Heures", ascending=True)
        fig_s = px.bar(df_s, x="Heures", y="Source", orientation="h", text="Heures", template="plotly_dark", color_discrete_sequence=["#A371F7"])
        fig_s.update_traces(texttemplate="%{text:.1f}h", textposition="outside", cliponaxis=False)
        fig_s.update_layout(height=260, margin=dict(l=5, r=45, t=10, b=5), xaxis=dict(range=[0, df_s["Heures"].max() * 1.35]), yaxis_title="")
        st.plotly_chart(fig_s, use_container_width=True)

    if not data["df_vid"].empty:
        st.subheader("🔥 Top Vidéos (28j)")
        st.dataframe(data["df_vid"][["Titre", "Heures", "Écoute (min)", "Abos"]], use_container_width=True, hide_index=True)

with tab2:
    st.subheader("🚀 Opportunités Promo")
    if not data["df_vid"].empty:
        for _, r in data["df_vid"].iterrows():
            duree = r["Écoute (min)"]
            taux = r["Conv (%)"]
            if taux >= 0.35 and duree >= 4.0:
                badge, typ, dur = "🌟 Priorité Abonnés", "Développer l'audience", "7 à 10 jours"
            elif duree >= 5.5:
                badge, typ, dur = "🔥 Boost Algorithme", "Vues de la vidéo", "4 à 5 jours"
            else:
                continue
            st.markdown(
                f"""
                <div class="promo-card">
                    <div style="font-size:0.85em; color:#58A6FF; font-weight:bold;">{badge}</div>
                    <div style="font-weight:bold; margin:4px 0;">{r['Titre'][:60]}</div>
                    <div style="font-size:0.85em;">🎯 {typ} • ⏳ {dur}</div>
                    <div style="font-size:0.8em; color:#8B949E;">Écoute moy. : {duree:.1f} min • Abos (28j) : +{r['Abos']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
