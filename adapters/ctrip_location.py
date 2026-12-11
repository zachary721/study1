"""Bounded public Ctrip identity/detail lookup, without search-service keys.

Search contract is the public homepage's online-globalsearch/allsearchbar.js:
POST /restapi/soa2/30668/search, form action=online/source=globalonline.
Shopping detail contract is its public page's 11557/SearchPoiOverview request.
Unlabelled autocomplete lat/lon are intentionally NOT treated as WGS84.
"""
from copy import deepcopy
import json
import re
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit, urlunsplit

from bs4 import BeautifulSoup
import httpx

from .common import AGENT, normalized
from .ctrip import coordinates


_CACHE={}
_LOCK=Lock()
_DETAIL_PATH=re.compile(r'^/(?:sight|shopping|food)/[A-Za-z0-9]+/\d+\.html$|^/yougourmet/restdetail/[A-Za-z0-9]+/\d+\.html$')
_SEARCH='https://m.ctrip.com/restapi/soa2/30668/search'
_OVERVIEW='https://m.ctrip.com/restapi/soa2/11557/SearchPoiOverview'


def detail_url(value):
    try:
        parts=urlsplit(str(value))
        if (parts.scheme not in {'http','https'} or parts.hostname!='you.ctrip.com' or parts.username or parts.password
                or parts.port not in (None,80,443) or not _DETAIL_PATH.fullmatch(parts.path)):
            return None
        return urlunsplit(('https','you.ctrip.com',parts.path,'',''))
    except ValueError:return None


def _request(url,deadline,*,form=None,body=None):
    # Destinations are fixed Ctrip HTTPS services or a strictly checked Ctrip
    # detail path. Never follow a server-selected redirect or forward cookies.
    if url not in {_SEARCH,_OVERVIEW} and not detail_url(url):
        raise ValueError('携程来源网址无效。')
    remaining=deadline-monotonic()
    if remaining<.15:raise TimeoutError('携程定位已达时间预算。')
    kwargs={'headers':{'User-Agent':AGENT},'timeout':httpx.Timeout(min(2.5,remaining),connect=min(1.5,remaining)),
            'follow_redirects':False}
    if form is not None:kwargs['data']=form
    if body is not None:kwargs['json']=body
    method='POST' if form is not None or body is not None else 'GET'
    with httpx.stream(method,url,**kwargs) as response:
        response.raise_for_status()
        if 300<=response.status_code<400:raise ValueError('携程页面重定向，未作为地点资料。')
        data=bytearray()
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data)>3_000_000 or monotonic()>=deadline:raise ValueError('携程页面超出读取预算。')
    return bytes(data)


def _cached(key,ttl,deadline,fetch):
    with _LOCK:
        item=_CACHE.get(key)
        if item and item[0]>monotonic():return deepcopy(item[1])
    try:
        result=fetch()
        seconds=60 if result is None else ttl
    except (httpx.HTTPError,ValueError,KeyError,TypeError,OSError,TimeoutError):
        result=None
        seconds=60
    with _LOCK:
        _CACHE[key]=(monotonic()+seconds,deepcopy(result))
        if len(_CACHE)>192:_CACHE.pop(next(iter(_CACHE)))
    return result


def clear_cache():
    with _LOCK:_CACHE.clear()


def _plain(value):
    return BeautifulSoup(value,'html.parser').get_text(' ',strip=True) if isinstance(value,str) else ''


def detail_from_state(state,url):
    """Return only the main entity, not recommended POIs elsewhere in state."""
    if not isinstance(state,dict):return None
    row=state.get('poiDetail') or state.get('restaurantDetail')
    if not isinstance(row,dict) or not row:return None
    name=_plain(row.get('poiName') or row.get('name') or row.get('restaurantName'))
    address=_plain(row.get('address'))
    if not name:return None
    result={'name':name,'address':address,'city':_plain(row.get('districtName')),'source':'携程旅行','url':url}
    lat,lng=coordinates(row)
    if lat is None and isinstance(row.get('baiduCoord'),dict):
        point=row['baiduCoord']
        lat,lng=coordinates({'coordinate':{'coordinateType':'BD09','latitude':point.get('lat'),'longitude':point.get('lon')}})
    if lat is not None and lng is not None and (lat or lng):
        result.update(lat=lat,lng=lng,coordinate_datum='WGS84')
    return result


def _html_detail(raw,url):
    soup=BeautifulSoup(raw,'html.parser')
    title=soup.title.get_text(' ',strip=True) if soup.title else ''
    if re.search(r'captcha|access denied|安全验证|验证码|登录',title,re.I):return None
    for script in soup.select('script#__NEXT_DATA__')[:4]:
        try:
            data=json.loads(script.string or script.get_text())['props']['pageProps']['initialState']
            result=detail_from_state(data,url)
            if result:return result
        except (ValueError,TypeError,KeyError):continue
    return None


def _overview(search_row,url,deadline):
    # ProductId/poiId are those actually published by the Ctrip search response.
    poi=search_row.get('poiId')
    business=search_row.get('productId')
    if not str(poi).isdigit() or not str(business).isdigit():return None
    data=json.loads(_request(_OVERVIEW,deadline,body={'PoiId':int(poi),'BusinessId':int(business),'Scene':'basic','PlateForm':2}))
    row=data.get('PoiOverviewInfo')
    if not isinstance(row,dict) or not row:return None
    if str(row.get('PoiId'))!=str(poi):return None
    result={'name':_plain(row.get('PoiName')),'address':_plain(row.get('PoiAddress')),
            'city':_plain(row.get('DistrictName')),'source':'携程旅行','url':url}
    # Only an explicitly typed Coordinate can be normalized. Search result
    # lat/lon have no published datum and are not a substitute for this field.
    coordinate=row.get('Coordinate') or row.get('coordinate')
    lat,lng=coordinates({'coordinate':coordinate}) if isinstance(coordinate,dict) else (None,None)
    if lat is not None and lng is not None and (lat or lng):
        result.update(lat=lat,lng=lng,coordinate_datum='WGS84')
    return result


def _search(city,query,deadline):
    keyword=query if normalized(city).removesuffix('市') in normalized(query) else city+' '+query
    data=json.loads(_request(_SEARCH,deadline,form={'action':'online','source':'globalonline','keyword':keyword[:100]}))
    return data.get('data') or []


def candidates(city,name,address='',*,known_urls=(),deadline=None):
    from .locations import _same_name,_city_matches,_address_city_agrees,addresses_match
    deadline=deadline or monotonic()+6
    located=[];unlocated=[];seen=set()
    def consider(item):
        if not item or not _address_city_agrees(city,item.get('address','')):return
        if not _city_matches(city,item.get('city'),item.get('address')):return
        if name and not _same_name(name,item.get('name',''),city):return
        if address and not addresses_match(address,item.get('address','')):return
        identity=(item.get('name'),item.get('address'),item.get('url'))
        if identity in seen:return
        seen.add(identity)
        if item.get('lat') is not None and item.get('lng') is not None:located.append(item)
        else:unlocated.append(item)
    for value in list(dict.fromkeys(map(str,known_urls)))[:2]:
        url=detail_url(value)
        if not url or monotonic()>deadline-.2:continue
        item=_cached(('detail',url),86400,deadline,lambda:_html_detail(_request(url,deadline),url))
        consider(item)
    if located:return {'candidates':located,'matched_without_coordinates':unlocated,'message':''}
    query=name or address
    if not query or monotonic()>deadline-.3:return {'candidates':located,'matched_without_coordinates':unlocated,'message':''}
    rows=_cached(('search',city,query),900,deadline,lambda:_search(city,query,deadline)) or []
    matched=[]
    for row in rows[:12] if isinstance(rows,list) else []:
        if not isinstance(row,dict):continue
        url=detail_url(row.get('url'))
        if not url or not _city_matches(city,row.get('districtName'),row.get('cityName')):continue
        if name and not _same_name(name,_plain(row.get('word')),city):continue
        matched.append((row,url))
    for row,url in matched[:2]:
        if monotonic()>deadline-.2:break
        if '/shopping/' in url:
            item=_cached(('overview',url),86400,deadline,lambda:_overview(row,url,deadline))
        else:
            item=_cached(('detail',url),86400,deadline,lambda:_html_detail(_request(url,deadline),url))
        consider(item)
    message='携程已匹配地点资料，但未返回带明确坐标类型的位置。' if unlocated and not located else ''
    return {'candidates':located,'matched_without_coordinates':unlocated,'message':message}
