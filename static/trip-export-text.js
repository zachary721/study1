const finite=Number.isFinite;
const clean=value=>String(value??'').replace(/\r\n?/g,'\n');
const shortDate=value=>{const m=/^\d{4}-(\d{2})-(\d{2})$/.exec(value??'');return m?`${Number(m[1])}.${Number(m[2])}`:clean(value);};
const clock=value=>`${String(Math.floor(value/60)).padStart(2,'0')}:${String(value%60).padStart(2,'0')}`;
const timing=entry=>entry.time || (finite(entry.start)&&finite(entry.end)?`${clock(entry.start)}–${clock(entry.end)}`:'时间待安排');
const oneLine=value=>clean(value).replace(/\s+/g,' ').trim();
const excerpt=value=>{const text=oneLine(value);return text.length>52?text.slice(0,51)+'…':text;};

export function exportTextPrice(place) {
  if(place.price_kind==='estimated') {
    const range=place.price_estimate_range;
    if(Array.isArray(range)&&range.every(finite))return `约 ${range[0]}–${range[1]} 元（估算）`;
    if(finite(place.cost))return `约 ${place.cost} 元（估算）`;
  }
  return finite(place.cost)?place.cost===0?'免费（请核实）':`参考 ${place.cost} 元`:'费用待核实';
}

export function formatTravelCopy(trip,days,{titles={},highlights={}}={}) {
  const r=trip.request??{},start=days[0]?.date??r.start_date??'',end=days.at(-1)?.date??start;
  const crossYear=start.slice(0,4)!==end.slice(0,4),range=start===end?shortDate(start):`${shortDate(start)}–${shortDate(end)}`;
  const perPerson=finite(r.budget)&&finite(r.people)&&r.people>0?Math.round(r.budget/r.people):null;
  const partial=days.length!==r.days;
  const budget=perPerson!==null?`，${partial?'全程':''}单人预算约 ${perPerson.toLocaleString('zh-CN')} 元`:'';
  const lines=[`✨${oneLine(r.destination)||'旅行'}${crossYear?'跨年 ':''}${days.length} 天计划｜${range}${budget}（住宿、往返交通另算，价格仅供参考，出发前再核实）`,''];
  days.forEach((day,position)=>{
    const index=Number.isInteger(day.index)?day.index:position;
    const holiday=day.date?.endsWith('-12-31')?'跨年夜':day.date?.endsWith('-01-01')?'元旦':'';
    const theme=oneLine(titles[index]) || holiday || (position===days.length-1&&days.length>1?'收尾':'城市漫游');
    lines.push(`📅D${index+1}｜${shortDate(day.date)} ${theme}`);
    if(!day.entries?.length)lines.push('▪️自由安排｜当天尚未添加行程');
    (day.entries??[]).forEach((entry,ordinal)=>{
      const place=entry.place??{},key=`D${index+1}-${ordinal+1}`;
      const description=excerpt(highlights[key] || place.description || place.reason || place.category);
      lines.push(`▪️${timing(entry)} ${oneLine(place.name)||'未命名地点'}｜${[exportTextPrice(place),description].filter(Boolean).join('，')}`);
    });
    if(day.note)lines.push(`当日备注：${oneLine(day.note)}`);
    lines.push('');
  });
  lines.push('💡小提醒：票价、人均消费和营业时间请在出发前核实，需预约的项目请提前查看官方信息。预估费用不含住宿及往返交通，行程可按当天情况调整。');
  return lines.join('\n');
}

export function markdownTravelCopy(text) {
  return clean(text).split('\n').map((line,index)=>index===0&&line.trim()?`# ${line}`:line.startsWith('📅')?`## ${line}`:line.startsWith('▪️')?'- '+line.slice(2).trim():line.startsWith('💡')?`> ${line}`:line).join('\n');
}

const xml=value=>clean(value).replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g,'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[char]));
let crcTable;
function crc32(bytes) {
  crcTable??=Array.from({length:256},(_,index)=>{let n=index;for(let bit=0;bit<8;bit++)n=n&1?0xedb88320^(n>>>1):n>>>1;return n>>>0;});
  let crc=0xffffffff;for(const value of bytes)crc=(crc>>>8)^crcTable[(crc^value)&255];return (crc^0xffffffff)>>>0;
}
function zip(files) {
  const encoder=new TextEncoder(),parts=[],directory=[];let offset=0,size=0;
  for(const [name,value] of Object.entries(files)) {
    const filename=encoder.encode(name),bytes=encoder.encode(value),crc=crc32(bytes);
    const local=new Uint8Array(30),view=new DataView(local.buffer);
    view.setUint32(0,0x04034b50,true);view.setUint16(4,20,true);view.setUint16(6,0x800,true);
    view.setUint16(12,33,true);view.setUint32(14,crc,true);view.setUint32(18,bytes.length,true);view.setUint32(22,bytes.length,true);view.setUint16(26,filename.length,true);
    parts.push(local,filename,bytes);
    const central=new Uint8Array(46),c=new DataView(central.buffer);
    c.setUint32(0,0x02014b50,true);c.setUint16(4,20,true);c.setUint16(6,20,true);c.setUint16(8,0x800,true);
    c.setUint16(14,33,true);c.setUint32(16,crc,true);c.setUint32(20,bytes.length,true);c.setUint32(24,bytes.length,true);c.setUint16(28,filename.length,true);c.setUint32(42,offset,true);
    directory.push(central,filename);size+=central.length+filename.length;offset+=local.length+filename.length+bytes.length;
  }
  const end=new Uint8Array(22),v=new DataView(end.buffer);v.setUint32(0,0x06054b50,true);v.setUint16(8,Object.keys(files).length,true);v.setUint16(10,Object.keys(files).length,true);v.setUint32(12,size,true);v.setUint32(16,offset,true);
  return new Blob([...parts,...directory,end],{type:'application/vnd.openxmlformats-officedocument.wordprocessingml.document'});
}

export function wordTravelCopy(text) {
  const paragraphs=clean(text).split('\n').map((line,index)=>{
    const style=index===0?'Title':line.startsWith('📅')?'Heading1':'Normal';
    return `<w:p><w:pPr><w:pStyle w:val="${style}"/></w:pPr><w:r><w:t xml:space="preserve">${xml(line)}</w:t></w:r></w:p>`;
  }).join('');
  return zip({
    '[Content_Types].xml':'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/></Types>',
    '_rels/.rels':'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
    'word/_rels/document.xml.rels':'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
    'word/styles.xml':'<?xml version="1.0" encoding="UTF-8"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Microsoft YaHei"/><w:sz w:val="22"/><w:color w:val="000000"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="120" w:line="320" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/></w:style><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:pPr><w:spacing w:after="240"/></w:pPr><w:rPr><w:b/><w:sz w:val="36"/></w:rPr></w:style><w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:pPr><w:keepNext/><w:spacing w:before="240" w:after="120"/></w:pPr><w:rPr><w:b/><w:sz w:val="28"/></w:rPr></w:style></w:styles>',
    'word/document.xml':`<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>${paragraphs}<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1080" w:right="1080" w:bottom="1080" w:left="1080"/></w:sectPr></w:body></w:document>`
  });
}
