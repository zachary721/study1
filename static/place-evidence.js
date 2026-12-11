export function liveRecord(place) {
  return place.evidence?.find(r=>r.origin==='live' && r.kind==='place');
}
export function scrapedLocation(place) {
  const record=liveRecord(place);
  const rating=place.evidence?.find(r=>r.platform==='携程旅行' && r.origin==='live' && r.kind==='rating');
  return {record,rating,features:(record?.text || '').split(' · ').slice(1).filter(v=>v&&!v.includes('票价')&&v!=='免费入园')};
}
