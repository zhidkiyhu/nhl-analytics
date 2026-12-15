from __future__ import annotations
import math, time, re, html as html_lib
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
from typing import Any
import requests
import xml.etree.ElementTree as ET
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NHL = "https://api-web.nhle.com/v1"
HEADERS = {"User-Agent": "NHL-Analytics-Personal/0.3", "Accept": "application/json"}
app = FastAPI(title="NHL Analytics", version="0.4.0")

# Sources are deliberately explicit: only NHL endpoints and the RSS feed below
# currently supply data to calculations. Other sources are shown as planned/
# manual verification until a stable, permitted data interface is implemented.
NEWS_FEEDS = [
    {"name":"Daily Faceoff","url":"https://www.dailyfaceoff.com/feed"},
    {"name":"ESPN NHL","url":"https://www.espn.com/espn/rss/nhl/news"},
]
SOURCE_CATALOG = [
 {"name":"NHL API","kind":"official","role":"Календарь, результаты, игровые протоколы и форма команд","url":"https://api-web.nhle.com","mode":"Автоматически"},
 {"name":"Daily Faceoff","kind":"news","role":"Новости: составы, вратари, травмы и изменения команд","url":"https://www.dailyfaceoff.com","mode":"RSS-лента"},
 {"name":"ESPN NHL","kind":"news","role":"Новости NHL о командах и игроках","url":"https://www.espn.com/nhl","mode":"RSS-лента"},
 {"name":"MoneyPuck","kind":"analytics","role":"xG, качество бросков, аналитика вратарей","url":"https://moneypuck.com","mode":"Пока не подключён"},
 {"name":"Natural Stat Trick","kind":"analytics","role":"Corsi, Fenwick, xGF/xGA, 5 на 5","url":"https://naturalstattrick.com","mode":"Пока не подключён"},
 {"name":"PuckPedia","kind":"roster","role":"Ростеры, контракты и транзакции","url":"https://puckpedia.com","mode":"Пока не подключён"},
 {"name":"Hockey-Reference","kind":"history","role":"Исторические сезоны и результаты","url":"https://www.hockey-reference.com","mode":"Пока не подключён"},
 {"name":"Фонбет","kind":"odds","role":"Коэффициенты и линии для сравнения","url":"https://www.fon.bet","mode":"Ручной ввод; автоматический импорт не подключён"}
]
SESSION = requests.Session()
SESSION.headers.update(HEADERS)
CACHE: dict[str, tuple[float, Any]] = {}
NEWS_CACHE: dict[str, tuple[float, Any]] = {}

def get_json(path: str, ttl: int = 120):
    key = path
    now = time.time()
    if key in CACHE and now - CACHE[key][0] < ttl:
        return CACHE[key][1]
    r = SESSION.get(NHL + path, timeout=18)
    r.raise_for_status()
    data = r.json()
    CACHE[key] = (now, data)
    return data


def clean_text(value):
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html_lib.unescape(value)).strip()

def fetch_news(force=False):
    now=time.time()
    if not force and "all" in NEWS_CACHE and now-NEWS_CACHE["all"][0] < 300:
        return NEWS_CACHE["all"][1]
    articles=[]; feeds=[]
    for feed in NEWS_FEEDS:
        try:
            r=SESSION.get(feed["url"],timeout=12); r.raise_for_status()
            root=ET.fromstring(r.content); count=0
            for item in root.findall('.//item')[:35]:
                title=clean_text(item.findtext('title','')); link=(item.findtext('link','') or '').strip()
                summary=clean_text(item.findtext('description',''))
                pub=item.findtext('pubDate','') or ''; published=None
                if pub:
                    try:
                        dt=parsedate_to_datetime(pub)
                        if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
                        published=dt.isoformat()
                    except Exception: published=pub
                if title and link:
                    articles.append({"source":feed['name'],"title":title,"summary":summary[:900],"url":link,"published":published}); count+=1
            feeds.append({"name":feed['name'],"status":"Подключена" if count else "Нет публикаций","items":count,"url":feed['url']})
        except Exception as e:
            feeds.append({"name":feed['name'],"status":"Ошибка загрузки","items":0,"url":feed['url'],"error":str(e)[:160]})
    unique={x['url']:x for x in articles}
    result={"articles":list(unique.values())[:60],"feeds":feeds,"updated_at":datetime.now(timezone.utc).isoformat()}
    NEWS_CACHE['all']=(now,result); return result

TEAM_TERMS={
 'ANA':['anaheim ducks','ducks'],'BOS':['boston bruins','bruins'],'BUF':['buffalo sabres','sabres'],'CGY':['calgary flames','flames'],
 'CAR':['carolina hurricanes','hurricanes','canes'],'CHI':['chicago blackhawks','blackhawks'],'COL':['colorado avalanche','avalanche'],
 'CBJ':['columbus blue jackets','blue jackets'],'DAL':['dallas stars'],'DET':['detroit red wings','red wings'],'EDM':['edmonton oilers','oilers'],
 'FLA':['florida panthers','panthers'],'LAK':['los angeles kings','la kings'],'MIN':['minnesota wild'],'MTL':['montreal canadiens','canadiens','habs'],
 'NSH':['nashville predators','predators'],'NJD':['new jersey devils','devils'],'NYI':['new york islanders','islanders'],'NYR':['new york rangers','rangers'],
 'OTT':['ottawa senators','senators'],'PHI':['philadelphia flyers','flyers'],'PIT':['pittsburgh penguins','penguins'],'SJS':['san jose sharks','sharks'],
 'SEA':['seattle kraken','kraken'],'STL':['st. louis blues','st louis blues','blues'],'TBL':['tampa bay lightning','lightning'],
 'TOR':['toronto maple leafs','maple leafs','leafs'],'UTA':['utah hockey club','utah mammoth'],'VAN':['vancouver canucks','canucks'],
 'VGK':['vegas golden knights','golden knights'],'WSH':['washington capitals','capitals'],'WPG':['winnipeg jets']}

def classify_news(text):
    t=text.lower(); rules={
      'Травма / здоровье':['injury','injured','out week','out indefinitely','injured reserve','upper-body','lower-body'],
      'Вратарь':['goalie','goaltender','starting goalie','starter','between the pipes'],
      'Состав / звенья':['lineup','line combination','forward line','defensive pair','scratch','scratched'],
      'Возвращение':['return','returns','back in','activated','reinstated'],
      'Дисквалификация':['suspension','suspended'],'Трансфер / обмен':['trade','traded','signed','waiver','acquired']}
    found=[label for label,words in rules.items() if any(word in t for word in words)]
    return found or ['Общая новость']

def news_for_game(away,home):
    data=fetch_news(); relevant=[]
    for item in data['articles']:
        text=(item['title']+' '+item['summary']).lower(); matched=[]
        for code in (away,home):
            if any(term in text for term in TEAM_TERMS.get(code,[])): matched.append(code)
        if matched:
            x=dict(item); x['teams']=matched; x['labels']=classify_news(text); relevant.append(x)
    return {'items':relevant[:18],'feeds':data['feeds'],'updated_at':data['updated_at'],'total_scanned':len(data['articles'])}

def name(v):
    if isinstance(v, dict): return v.get("default") or next(iter(v.values()), "")
    return str(v or "")

def team_code(team):
    if not isinstance(team, dict): return ""
    return team.get("abbrev") or team.get("teamAbbrev") or ""

def schedule_for(day: str):
    data = get_json(f"/score/{day}", ttl=60)
    games = data.get("games", [])
    out=[]
    for g in games:
        a=g.get("awayTeam") or {}; h=g.get("homeTeam") or {}
        out.append({
            "id":str(g.get("id","")), "date":g.get("gameDate",day),
            "start":g.get("startTimeUTC"), "state":g.get("gameState") or g.get("gameScheduleState") or "",
            "away":team_code(a), "home":team_code(h),
            "away_name":name(a.get("placeName")) or name(a.get("commonName")) or team_code(a),
            "home_name":name(h.get("placeName")) or name(h.get("commonName")) or team_code(h),
            "away_score":a.get("score"), "home_score":h.get("score"),
            "venue":name((g.get("venue") or {}).get("default"))
        })
    return out

def season_for(d: date):
    y=d.year if d.month>=7 else d.year-1
    return f"{y}{y+1}"

def recent_form(team: str, day: date):
    payload=get_json(f"/club-schedule-season/{team}/{season_for(day)}", ttl=900)
    games=[]
    for g in payload.get("games",[]) or []:
        gd=g.get("gameDate")
        if not gd or gd >= day.isoformat(): continue
        if str(g.get("gameState","")).upper() not in {"OFF","FINAL","FINAL_OT","FINAL_SO"}: continue
        a=g.get("awayTeam") or {}; h=g.get("homeTeam") or {}
        if team not in {team_code(a),team_code(h)} or a.get("score") is None or h.get("score") is None: continue
        is_home=team_code(h)==team
        gf=int(h["score"] if is_home else a["score"]); ga=int(a["score"] if is_home else h["score"])
        state=str(g.get("gameState","")).upper()
        ot=state in {"FINAL_OT","FINAL_SO"} or (g.get("gameOutcome") or {}).get("lastPeriodType") in {"OT","SO"}
        games.append({"date":gd,"gf":gf,"ga":ga,"win":gf>ga,"otl":gf<ga and ot})
    games.sort(key=lambda x:x["date"])
    def summary(xs):
        n=len(xs)
        if not n:return {"gp":0,"w":0,"l":0,"otl":0,"gfpg":None,"gapg":None,"diff":None,"points_pct":None}
        w=sum(x["win"] for x in xs); otl=sum(x["otl"] for x in xs)
        gf=sum(x["gf"] for x in xs); ga=sum(x["ga"] for x in xs)
        return {"gp":n,"w":w,"l":n-w-otl,"otl":otl,"gfpg":gf/n,"gapg":ga/n,"diff":(gf-ga)/n,"points_pct":(2*w+otl)/(2*n)}
    latest=games[-1] if games else None
    rest=max(0,(day-date.fromisoformat(latest["date"])).days-1) if latest else None
    return {"last5":summary(games[-5:]),"last10":summary(games[-10:]),"last20":summary(games[-20:]),"rest_days":rest,"games":games[-20:]}

def poisson_pmf(k,lam): return math.exp(-lam)*(lam**k)/math.factorial(k)

def score_probabilities(home_lam,away_lam,max_goals=12):
    hp=[poisson_pmf(i,home_lam) for i in range(max_goals+1)]; ap=[poisson_pmf(i,away_lam) for i in range(max_goals+1)]
    ph=pd=pa=hm=aplus=0.0; totals={}; ht={}; at={}
    for h,ph0 in enumerate(hp):
      for a,pa0 in enumerate(ap):
        q=ph0*pa0
        if h>a: ph+=q
        elif h==a: pd+=q
        else: pa+=q
        if h-a>=2: hm+=q
        if a-h>=-1: aplus+=q
        totals[h+a]=totals.get(h+a,0)+q; ht[h]=ph0; at[a]=pa0
    over=lambda dist,line:sum(v for k,v in dist.items() if k>line)
    under=lambda dist,line:sum(v for k,v in dist.items() if k<line)
    return {'home_reg':ph,'draw_reg':pd,'away_reg':pa,'home_minus15':hm,'away_plus15':aplus,
      'game_over55':over(totals,5.5),'game_under55':under(totals,5.5),'game_over65':over(totals,6.5),'game_under65':under(totals,6.5),
      'home_over25':over(ht,2.5),'home_under25':under(ht,2.5),'away_over25':over(at,2.5),'away_under25':under(at,2.5)}

def make_analysis(game,landing,box):
    gd=date.fromisoformat(game['date']); away=game['away']; home=game['home']
    af=recent_form(away,gd); hf=recent_form(home,gd)
    avg=lambda v,d:v if isinstance(v,(int,float)) else d
    league=3.05; hgf=avg(hf['last10']['gfpg'],league); hga=avg(hf['last10']['gapg'],league)
    agf=avg(af['last10']['gfpg'],league); aga=avg(af['last10']['gapg'],league)
    hr=hf['rest_days']; ar=af['rest_days']
    hx=max(1.35,min(4.5,(hgf+aga)/2+0.12)); ax=max(1.35,min(4.5,(agf+hga)/2))
    if hr is not None and ar is not None:
        hx+=max(-.10,min(.10,(hr-ar)*.035)); ax+=max(-.10,min(.10,(ar-hr)*.035))
    pr=score_probabilities(hx,ax)
    defs=[('Победа хозяев в основное время','home_reg','Исход 1X2 за 60 минут.'),('Ничья в основное время','draw_reg','Равный счёт после 60 минут.'),('Победа гостей в основное время','away_reg','Исход 1X2 за 60 минут.'),
      ('Хозяева −1.5','home_minus15','Победа хозяев минимум в 2 шайбы.'),('Гости +1.5','away_plus15','Гости не проиграют в 2 и более шайб.'),
      ('Тотал матча больше 5.5','game_over55','Распределение суммарных шайб.'),('Тотал матча меньше 5.5','game_under55','Распределение суммарных шайб.'),
      ('Тотал матча больше 6.5','game_over65','Распределение суммарных шайб.'),('Тотал матча меньше 6.5','game_under65','Распределение суммарных шайб.'),
      (f'Тотал {home} больше 2.5','home_over25','Индивидуальные голы хозяев.'),(f'Тотал {home} меньше 2.5','home_under25','Индивидуальные голы хозяев.'),
      (f'Тотал {away} больше 2.5','away_over25','Индивидуальные голы гостей.'),(f'Тотал {away} меньше 2.5','away_under25','Индивидуальные голы гостей.')]
    candidates=[{'market':n,'probability':max(0,min(1,pr[k])),'why':why} for n,k,why in defs]
    news=news_for_game(away,home)
    return {'model':'Poisson score distribution + recent-form baseline v0.4.0',
      'warning':'Экспериментальная оценка, не откалибрована и не прошла rolling backtest. Вероятность сама по себе не означает выгодную ставку.',
      'best':max(candidates,key=lambda x:x['probability']),'candidates':candidates,
      'expected_goals':{'home':round(hx,2),'away':round(ax,2),'total':round(hx+ax,2)},'forms':{'home':hf,'away':af},'news':news,
      'notes':['Модель оценивает исходы 1X2 в основное время, форы, тоталы матча и индивидуальные тоталы команд.',
       'Новости автоматически загружаются из RSS Daily Faceoff и ESPN NHL и сопоставляются с командами по упоминаниям.',
       'Новости пока показываются как сигналы и не меняют числовую вероятность автоматически.',
       'Периоды и рынки игроков пока не рассчитываются: нужны данные по периодам, игровому времени, броскам и очкам.',
       'Заголовок новости не считается подтверждением травмы или стартового вратаря.',
       'Коэффициенты Фонбет не загружаются автоматически; value/EV не рассчитывается.'], 'status':(landing or {}).get('gameState') or game.get('state','')}

@app.get("/", response_class=HTMLResponse)
def index():
    return (ROOT/"static"/"index.html").read_text(encoding="utf-8")

@app.get("/api/schedule/{day}")
def api_schedule(day: str):
    try: date.fromisoformat(day)
    except ValueError: raise HTTPException(400,"Дата должна быть YYYY-MM-DD")
    try: return {"date":day,"games":schedule_for(day),"source":"NHL API","updated_at":datetime.utcnow().isoformat()+"Z"}
    except requests.RequestException as e: raise HTTPException(502,f"NHL API недоступен: {e}")

@app.get("/api/game/{game_id}")
def api_game(game_id: str):
    try:
        landing=get_json(f"/gamecenter/{game_id}/landing",ttl=30)
        try: box=get_json(f"/gamecenter/{game_id}/boxscore",ttl=30)
        except requests.RequestException: box={}
        a=landing.get("awayTeam") or {}; h=landing.get("homeTeam") or {}
        return {"landing":landing,"boxscore":box,"away":team_code(a),"home":team_code(h)}
    except requests.RequestException as e: raise HTTPException(502,f"Не удалось получить матч: {e}")

@app.get("/api/analyze/{game_id}")
def api_analyze(game_id: str):
    try:
        landing=get_json(f"/gamecenter/{game_id}/landing",ttl=30)
        try: box=get_json(f"/gamecenter/{game_id}/boxscore",ttl=30)
        except requests.RequestException: box={}
        a=landing.get("awayTeam") or {}; h=landing.get("homeTeam") or {}
        gd=landing.get("gameDate") or date.today().isoformat()
        game={"id":game_id,"date":gd,"away":team_code(a),"home":team_code(h),"state":landing.get("gameState","")}
        analysis=make_analysis(game,landing,box)
        return {"game":game,"analysis":analysis,"landing":landing,"boxscore":box}
    except requests.RequestException as e: raise HTTPException(502,f"Не удалось загрузить данные для анализа: {e}")
    except Exception as e: raise HTTPException(500,f"Ошибка анализа: {e}")

@app.get("/api/news")
def api_news(): return fetch_news(force=True)

@app.get("/api/sources")
def api_sources():
    news=fetch_news(); statuses={x['name']:x for x in news['feeds']}; out=[]
    for item in SOURCE_CATALOG:
        if item['name']=='NHL API': status='Подключён к данным и расчётам'
        elif item['name'] in statuses: status=statuses[item['name']]['status']+' · новости'
        else: status=item['mode']
        out.append({**item,'status':status})
    return {'sources':out,'news_updated_at':news['updated_at']}

@app.get("/api/health")
def health():
    return {"app":"NHL Analytics","version":"0.4.0","mode":"paper-analysis","real_betting":False}
