"""Source-backed location lookup and explicit coordinate parsing, never LLM coordinates."""
from functools import lru_cache
from html import unescape
import math
import os
import re
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from eviltransform import bd2wgs, gcj2wgs

from .common import normalized


def map_key(repository=None):
    return (repository.setting("amap_web_key") if repository else "") or os.getenv("AMAP_WEB_KEY", "").strip()


def point(lat, lng, datum="WGS84"):
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("请输入有效的纬度和经度。") from None
    if not math.isfinite(lat+lng) or abs(lat)>90 or abs(lng)>180 or lat==lng==0:
        raise ValueError("经纬度超出有效范围。")
    if datum=="GCJ02":
        lat, lng = gcj2wgs(lat, lng)
    elif datum=="BD09":
        lat, lng = bd2wgs(lat, lng)
    elif datum!="WGS84":
        raise ValueError("坐标类型无效。")
    return {"lat": lat, "lng": lng, "coordinate_datum": "WGS84"}


def address_from_text(text):
    text=_address_text(text)
    # Read an actual street/house number from the source; never turn the city
    # in a review or the query keyword into a physical address.
    match=re.search(r"[\u4e00-\u9fffA-Za-z0-9]{1,26}(?:路|街|巷|里|弄|道)[\u4e00-\u9fffA-Za-z0-9\-]{0,18}?\d+(?:-\d+)?号(?:\d+弄\d+号)?", text)
    return match.group(0)[:160] if match else ""


def _address_text(value):
    value=unescape(re.sub(r'<[^>]*>', '', str(value or '')))
    value=re.sub(r'[\r\n\t]+', ' ', value)
    # Keep the physical location after a narrative introduction, never the
    # introduction itself (the former greedy address regexp swallowed it).
    introductions=list(re.finditer(r'(?:资料|信息|页面|网页|公开资料|来源资料)?(?:显示|标注|介绍|记载|提到)?(?:位于|坐落于)|(?:详细地址|门店地址|店铺地址|地址|店址)\s*(?:(?:为|是|在)\s*[:：]?|[:：])',value))
    if introductions:value=value[introductions[-1].end():]
    value=re.sub(r'^(?:据[^，,。]{0,24}[，,]\s*|资料显示\s*|目前资料(?:显示)?\s*)','',value.strip())
    value=value.strip(' \"\'`*：:，,；;/／')
    return re.sub(r'\s+', ' ', value)


def clean_address(value):
    """Strip prose/Markdown from an address while preserving a real door number."""
    cleaned=_address_text(value)
    found=address_from_text(cleaned)
    if found:
        after=cleaned[cleaned.find(found)+len(found):]
        token=r'(?:[0-9A-Za-z一二三四五六七八九十百零东西南北中-]{0,12}(?:号楼|幢|栋|单元|楼|室|层|厅|入口|出口)|(?:[东西南北中]门?)?(?:入口|出口|对面|旁))'
        suffix=re.match(r'\s*((?:'+token+r'\s*){1,6}|[（(](?:'+token+r'\s*){1,6}[）)])',after)
        return (found+(suffix[1].strip() if suffix else ''))[:400]
    return re.split(r'[，,。；;\n]',cleaned,maxsplit=1)[0].strip()[:400]


def address_key(value):
    value=address_from_text(value)
    if not value:return ''
    # Province/city/district additions do not change the street and exact door.
    return normalized(re.split(r'(?:省|市|区|县|镇|乡|街道)',value)[-1])


def addresses_match(first,second):
    a,b=address_key(first),address_key(second)
    return bool(a and b and a==b)


def _same_name(first,second,city=''):
    a,b=normalized(first),normalized(second)
    prefix=normalized(city).removesuffix('市')
    if prefix:
        a=a.removeprefix(prefix).removeprefix('市')
        b=b.removeprefix(prefix).removeprefix('市')
    return bool(a and a==b)


def _city_matches(city,*values):
    key=normalized(city).removesuffix('市')
    return bool(key and any(key in normalized(str(value or '')) for value in values))


def _address_city_agrees(city,address):
    return not re.search(r'[\u4e00-\u9fff]{2,8}市',address or '') or _city_matches(city,address)


def coordinates_from_text(text, datum="WGS84"):
    text=text.strip()
    for raw in re.findall(r"https?://[^\s<>]+", text):
        try:
            raw=raw.rstrip("，。；,;")
            parts=urlsplit(raw);query=parse_qs(parts.query)
            if parts.username or parts.password:continue
            host=(parts.hostname or "").lower()
            if host in {"uri.amap.com", "www.amap.com", "amap.com"} and "position" in query:
                lng,lat=query["position"][0].split(",")
                system=query.get('coordinate',['gaode'])[0].lower()
                if system not in {'gaode','wgs84'}:continue
                return [{**point(lat,lng,"WGS84" if system=='wgs84' else "GCJ02"),"name":"高德分享位置","source":"地图分享链接","url":raw}]
            if host in {"www.openstreetmap.org", "openstreetmap.org"} and "mlat" in query and "mlon" in query:
                return [{**point(query['mlat'][0],query['mlon'][0]),"name":"地图分享位置","source":"地图分享链接","url":raw}]
            if host in {"www.openstreetmap.org", "openstreetmap.org"}:
                match=re.search(r"map=\d+/([\d.-]+)/([\d.-]+)",parts.fragment)
                if match:return [{**point(*match.groups()),"name":"地图分享位置","source":"地图分享链接","url":raw}]
        except (ValueError,IndexError):
            continue
    lat=re.search(r"(?:纬度|latitude|lat)\s*[:：=]?\s*(-?\d+(?:\.\d+)?)",text,re.I)
    lng=re.search(r"(?:经度|longitude|lng|lon)\s*[:：=]?\s*(-?\d+(?:\.\d+)?)",text,re.I)
    if lat and lng:
        return [{**point(lat[1],lng[1],datum),"name":"文字中的经纬度","source":"粘贴坐标"}]
    # Unlabelled integers are usually door numbers, not coordinates.
    pair=re.fullmatch(r"\s*(-?\d{1,3}\.\d{3,})\s*[,，;；\s]\s*(-?\d{1,3}\.\d{3,})\s*",text)
    if not pair:return []
    a,b=map(float,pair.groups());options=[]
    for lat,lng,name in [(a,b,"纬度在前"),(b,a,"经度在前")]:
        try:options.append({**point(lat,lng,datum),"name":name,"source":"粘贴坐标"})
        except ValueError:pass
    return options


def _string(value):
    return value if isinstance(value,str) else ""


@lru_cache(maxsize=256)
def amap_candidates(city, query, key, period):
    if not key:return []
    response=httpx.get("https://restapi.amap.com/v3/place/text",params={"key":key,"city":city,"citylimit":"true","keywords":query[:100],"offset":6,"page":1,"extensions":"all"},timeout=httpx.Timeout(4,connect=2),follow_redirects=False)
    response.raise_for_status();data=response.json()
    if not isinstance(data,dict) or data.get("status")!="1":
        raise ValueError("地图定位服务未返回结果，请检查高德 Web 服务 Key 与服务权限。")
    results=[];city_key=normalized(city).removesuffix("市")
    for row in (data.get("pois") or [])[:6]:
        if not isinstance(row,dict):continue
        local=_string(row.get("cityname")) or _string(row.get("pname"))
        if city_key and city_key not in normalized(local):continue
        location=_string(row.get("location"));name=_string(row.get("name"))
        if not name or not re.fullmatch(r"[A-Za-z0-9]+",_string(row.get("id"))):continue
        try:
            lng,lat=location.split(",");geo=point(lat,lng,"GCJ02")
        except ValueError:continue
        address="".join(_string(row.get(field)) for field in ("cityname","adname","address"))
        url="https://uri.amap.com/marker?"+urlencode({"position":location,"name":name,"coordinate":"gaode","src":"TravelAI"})
        photo=next((_string(p.get("url")) for p in (row.get("photos") or []) if isinstance(p,dict) and _string(p.get("url")).startswith("https://")),"")
        results.append({**geo,"id":row["id"],"name":name,"address":address[:400],"source":"高德地图","url":url,"image":photo})
    return results


@lru_cache(maxsize=256)
def amap_geocode(city,address,key,period):
    """Resolve a supplied street/door, accepting only door/POI level results."""
    if not key or not address_key(address):return []
    response=httpx.get('https://restapi.amap.com/v3/geocode/geo',
        params={'key':key,'city':city,'address':clean_address(address)},
        timeout=httpx.Timeout(3,connect=1.5),follow_redirects=False)
    response.raise_for_status();data=response.json()
    if not isinstance(data,dict) or data.get('status')!='1':raise ValueError('地址定位服务未返回结果。')
    rows=[]
    for row in (data.get('geocodes') or [])[:6]:
        if not isinstance(row,dict) or row.get('level') not in {'门牌号','兴趣点'}:continue
        formatted=_string(row.get('formatted_address'))
        if not _city_matches(city,row.get('city'),formatted) or not addresses_match(address,formatted):continue
        try:
            location=_string(row.get('location'));lng,lat=location.split(',');geo=point(lat,lng,'GCJ02')
        except ValueError:continue
        url='https://uri.amap.com/marker?'+urlencode({'position':location,'name':formatted,'coordinate':'gaode','src':'TravelAI'})
        rows.append({**geo,'name':formatted,'address':clean_address(formatted),'source':'高德地理编码',
                     'url':url,'match_method':'address','precision':row['level']})
    return rows


def exact_candidate(place, rows):
    matches=[row for row in rows if normalized(row.get("name", ""))==normalized(place.name)]
    if place.address:
        address=normalized(clean_address(place.address))
        matched=[row for row in matches if addresses_match(place.address,row.get('address','')) or
                 not address_key(place.address) and len(address)>=5 and address==normalized(clean_address(row.get('address','')))]
        if matched:matches=matched
        elif any(row.get('address') for row in matches):return None
    return matches[0] if len(matches)==1 else None


def _known_candidates(city,name,address,known):
    rows=[]
    for place in known:
        if name and not _same_name(name,place.name,city):continue
        if address and not addresses_match(address,place.address):continue
        if not name and not address:continue
        if not _address_city_agrees(city,place.address):continue
        if place.lat is None or place.lng is None:continue
        if not (place.coordinate_datum=='WGS84' or place.source in {'携程旅行','高德地图'}):continue
        datum_of_place='GCJ02' if place.source=='高德地图' and place.coordinate_datum!='WGS84' else 'WGS84'
        try:geo=point(place.lat,place.lng,datum_of_place)
        except ValueError:continue
        rows.append({**geo,'name':place.name,'address':clean_address(place.address),
            'source':getattr(place,'location_source','') or place.source or '当前旅行',
            'url':str(getattr(place,'location_url',None) or place.url or ''),'match_method':'known'})
    return rows


def _unique(rows):
    unique={}
    for row in rows:
        if row.get('lat') is None or row.get('lng') is None:continue
        unique.setdefault((round(row['lat'],5),round(row['lng'],5),normalized(row.get('name',''))),row)
    return list(unique.values())[:8]


def _strong_indexes(city,name,address,rows):
    strong=[]
    for i,row in enumerate(rows):
        if row.get('coordinate_datum')!='WGS84':continue
        if not _address_city_agrees(city,row.get('address','')):continue
        if address:
            if not addresses_match(address,row.get('address','')):continue
            if name and row.get('match_method')!='address' and not _same_name(name,row.get('name',''),city):continue
        elif not name or not _same_name(name,row.get('name',''),city):continue
        if row.get('match_method')=='known' or _city_matches(city,row.get('city'),row.get('address')):
            strong.append(i)
    return strong


def _ctrip(city,name,address,known,deadline):
    from .ctrip_location import candidates,detail_url
    urls=[str(place.url) for place in known if place.url and detail_url(place.url)
          and (not name or _same_name(name,place.name,city))
          and (not address or not place.address or addresses_match(address,place.address))]
    return candidates(city,name,address,known_urls=urls,deadline=deadline)


def locate_place(place,city,key='',*,known=(),deadline=None):
    """One unique verified location only; budget/caches apply without map keys."""
    deadline=deadline or monotonic()+6
    address=address_from_text(place.address) or address_from_text(place.description+' '+place.reason)
    rows=_unique(_known_candidates(city,place.name,address,known))
    strong=_strong_indexes(city,place.name,address,rows)
    if len(strong)==1:return rows[strong[0]]
    if len(strong)>1:return None
    if key and monotonic()<deadline-2.5:
        try:rows.extend(amap_candidates(city,place.name,key,int(monotonic()//900)))
        except (httpx.HTTPError,ValueError,TypeError,OSError):pass
        rows=_unique(rows);strong=_strong_indexes(city,place.name,address,rows)
        if len(strong)==1:return rows[strong[0]]
        if len(strong)>1:return None
        if address and monotonic()<deadline-2.5:
            try:rows.extend(amap_geocode(city,address,key,int(monotonic()//900)))
            except (httpx.HTTPError,ValueError,TypeError,OSError):pass
            rows=_unique(rows);strong=_strong_indexes(city,place.name,address,rows)
            if len(strong)==1:return rows[strong[0]]
            if len(strong)>1:return None
    if monotonic()<deadline-.25:
        rows.extend(_ctrip(city,place.name,address,[place,*known],deadline)['candidates'])
    rows=_unique(rows);strong=_strong_indexes(city,place.name,address,rows)
    return rows[strong[0]] if len(strong)==1 else None


def _web_candidates(city,name,address,repository,deadline,materials=()):
    """Preserve configured search/entity and opt-in geocoder fallback."""
    from .enrichment import _search_sources,_read_entity_page,_geocode,_point
    from .search import search_configuration
    from .webpages import PageError
    from .common import evidence
    from ..planning.models import Place
    target=Place(name=(name or address)[:120],category='景点',address=address)
    for item in materials:
        if item.get('url') and item.get('address'):
            target.evidence.append(evidence('携程旅行','place','live',url=item['url'],
                text=item.get('name','')+' · 地址：'+item['address']))
    rows=[];sources=[]
    configuration=search_configuration(repository)
    if configuration[1] and monotonic()<deadline-3.5:
        try:sources=_search_sources(target,city,configuration)[:3]
        except (httpx.HTTPError,ValueError,TypeError,OSError):pass
    for source in sources:
        if not source.url or monotonic()>=deadline-.2:break
        url=str(source.url)
        # A share URL provides explicit coordinates, not a coordinate guessed
        # from its search snippet. Its identity still needs user confirmation.
        mapped=coordinates_from_text(url)
        if mapped:
            rows.extend({**item,'name':source.text.partition(' · ')[0][:120],
                         'source':'联网地图资料','match_method':'map_share'} for item in mapped)
            continue
        try:
            facts,final=_read_entity_page(url,target,city,deadline)
            if _point(facts.get('lat'),facts.get('lng')):
                rows.append({**facts,'name':target.name,'source':'联网地点资料','url':final})
            if facts.get('address'):
                target.address=clean_address(facts['address'])
                target.evidence.append(evidence('联网搜索','place','live',url=final,
                                               text=target.name+' · 地址：'+target.address))
        except (PageError,httpx.HTTPError,ValueError,TypeError,OSError):continue
    if not rows and os.getenv('TRAVELAI_GEOCODER_URL') and monotonic()<deadline-.5:
        try:
            _geocode(target,city,deadline)
            if target.lat is not None and target.lng is not None:
                urls=[str(record.url) for record in target.evidence if record.url]
                rows.append({**point(target.lat,target.lng),'name':target.name,'address':target.address,
                             'source':'已配置的地理编码服务','url':urls[0] if urls else ''})
        except (PageError,httpx.HTTPError,ValueError,TypeError,OSError):pass
    return rows


def lookup_location(city,query,*,repository,known=(),network=False,datum="WGS84",name=""):
    if not query.strip():raise ValueError('请填写地点名称或地址。')
    coordinates=coordinates_from_text(query,datum)
    address=address_from_text(query)
    if coordinates:
        selected=0 if len(coordinates)==1 else None
        return {"candidates":coordinates,"address":address,"message":"已识别位置，可在地图预览。",
                "auto_select_index":selected,"strong_match":selected is not None}
    target_name=name.strip()
    if not target_name and not address:
        target_name=query.strip()[:120]
    elif not target_name and address:
        prefix=re.split(r'[/／\n]|(?:资料|信息|页面)?(?:显示)?位于|地址\s*[:：]',query,maxsplit=1)[0].strip()
        if prefix and not address_from_text(prefix) and len(prefix)<=120:
            target_name=prefix
    rows=_unique(_known_candidates(city,target_name,address,known))
    strong=_strong_indexes(city,target_name,address,rows)
    messages=[];key=''
    if network and len(strong)!=1 and len(strong)<2:
        deadline=monotonic()+8
        key=map_key(repository)
        period=int(monotonic()//900)
        if key:
            try:
                if address and not target_name:
                    rows.extend(amap_geocode(city,address,key,period))
                else:
                    keywords=(target_name+' '+address).strip() if address else target_name
                    rows.extend(amap_candidates(city,keywords,key,period))
                rows=_unique(rows)
                strong=_strong_indexes(city,target_name,address,rows)
                if address and not strong and target_name and monotonic()<deadline-2.5:
                    rows.extend(amap_geocode(city,address,key,period))
            except (httpx.HTTPError,ValueError,TypeError,OSError):
                messages.append('地图地址查找暂未成功。')
        rows=_unique(rows);strong=_strong_indexes(city,target_name,address,rows)
        materials=[]
        if not strong and monotonic()<deadline-.25:
            result=_ctrip(city,target_name,address,known,min(deadline,monotonic()+4))
            rows.extend(result['candidates'])
            materials=result.get('matched_without_coordinates',[])
            if result.get('message'):messages.append(result['message'])
        if not rows and monotonic()<deadline-.25:
            rows.extend(_web_candidates(city,target_name,address,repository,deadline,materials))
    rows=_unique(rows);strong=_strong_indexes(city,target_name,address,rows)
    selected=strong[0] if len(strong)==1 else None
    if selected is not None:
        actual=rows[selected].get('address')
        address=clean_address(actual) if actual else address
        message='已匹配明确位置，可在地图预览。'
    elif rows:
        message='发现多个位置或相近地点，请选择实际门店后确认。'
    else:
        messages.append('未取得可核实的位置，请核对门牌地址或在地图上选点。')
        if network and not key:
            messages.append('按具体地址定位，可在「地点定位」中配置高德 Web 服务 Key。')
        message=' '.join(dict.fromkeys(messages))
    return {'candidates':rows,'address':address,'message':message,
            'auto_select_index':selected,'strong_match':selected is not None}
