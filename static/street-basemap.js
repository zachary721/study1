import {e} from './ui.js';

const attribution = {
  amap: '© <a href="https://www.amap.com/">高德地图</a>',
  osm: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  carto: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · © <a href="https://carto.com/attributions">CARTO</a>'
};

let atlas, cities;
function regionalImage() {
  if (!atlas) {
    const image = new Image();
    image.src = '/static/assets/regional-map.webp';
    atlas = image.decode().then(() => image).catch(error => { atlas = null; throw error; });
  }
  return atlas;
}

function regionalLayer() {
  const layer = L.gridLayer({zIndex:0, attribution:'<a href="https://www.naturalearthdata.com/">Natural Earth</a>'});
  layer.createTile = ({x,y,z}, done) => {
    const tile = document.createElement('canvas');
    tile.width = tile.height = 256;
    regionalImage().then(image => {
      const size = image.width / 2**z;
      tile.getContext('2d').drawImage(image, x*size, y*size, size, size, 0, 0, 256, 256);
      done(null, tile);
    }).catch(error => done(error, tile));
    return tile;
  };
  return layer;
}

function streetLayer(source) {
  const layer = L.gridLayer({attribution:attribution[source], zIndex:2, maxZoom:19, keepBuffer:1});
  layer.createTile = ({x,y,z}, done) => {
    const tile = document.createElement('img');
    tile.alt = '';
    tile.dataset.cell = [x,y,z].join('/');
    const controller = new AbortController();
    tile.cancel = () => controller.abort();
    const timeout = setTimeout(tile.cancel, 7500);
    (async () => {
      let url;
      try {
        const res = await fetch('/api/map/tiles/'+source+'/'+z+'/'+x+'/'+y, {signal:controller.signal});
        if (!res.ok) throw Error('街道图块暂不可用');
        url = URL.createObjectURL(await res.blob());
        tile.src = url;
        await tile.decode();
        tile.dataset.detail = res.headers.get('X-Map-Detail') || 'street';
        done(null, tile);
      } catch (err) {
        tile.dataset.detail = 'missing';
        done(err, tile);
      } finally {
        clearTimeout(timeout);
        if (url) URL.revokeObjectURL(url);
      }
    })();
    return tile;
  };
  layer.on('tileunload', ({tile}) => tile.cancel?.());
  return layer;
}

// Projection changes must move both the markers and the view. Panning and zooming
// within the same provider keep the user's viewport.
export function attachBasemap(map, caption, sources, position, locationStatus, {preserveViewport=false}={}) {
  let current = -1, street, region, labels, restore, timer, disposed = false;
  const message = document.createElement('span');
  const retry = document.createElement('button');
  retry.type = 'button';
  retry.className = 'textbtn';
  retry.textContent = '重试街道地图';
  retry.hidden = true;
  caption.replaceChildren(message, retry);

  function labelRegion() {
    if (!labels || !cities) return;
    cities.then(rows => {
      if (!labels || disposed) return;
      labels.clearLayers();
      const used = [];
      for (const [name,lat,lng] of rows) {
        if (!map.getBounds().contains([lat,lng])) continue;
        const point = map.latLngToContainerPoint([lat,lng]);
        if (used.some(p => Math.abs(p.x-point.x)<86 && Math.abs(p.y-point.y)<28)) continue;
        used.push(point);
        L.marker([lat,lng], {interactive:false, keyboard:false, zIndexOffset:-1000,
          icon:L.divIcon({className:'regional-label',html:e(name),iconSize:null})
        }).addTo(labels);
        if (used.length >= 18) break;
      }
    }).catch(()=>{});
  }
  function showRegional() {
    if (!region) region = regionalLayer().addTo(map);
  }
  function clearRegion() {
    if (labels) {labels.remove(); labels = null;}
    if (region) {region.remove(); region = null;}
  }
  function offline() {
    current = sources.length;
    if (street) {street.remove(); street = null;}
    position('world');
    if (!preserveViewport) {
      restore = {center:map.getCenter(), zoom:map.getZoom()};
      if (restore.zoom > 7) map.setView(restore.center, 7, {animate:false});
    }
    showRegional();
    labels = L.layerGroup().addTo(map);
    if (!cities) cities = fetch('/static/assets/regional-cities.json').then(r=>r.json()).catch(err=>{cities=null;throw err;});
    labelRegion();
    message.textContent = preserveViewport ? locationStatus+' · 街道底图暂不可用' : '区域地图 · 街道底图暂不可用';
    retry.hidden = false;
  }
  function inspect() {
    if (!street || disposed) return;
    const bounds = map.getPixelBounds();
    const zoom = map.getZoom();
    const cells = [...street.getContainer().querySelectorAll('[data-cell]')].filter(tile => {
      const [x,y,z] = tile.dataset.cell.split('/').map(Number);
      const world = 256 * 2**z;
      const offset = Math.round((bounds.getCenter().x - (x+.5)*256)/world)*world;
      return z === zoom && (x+1)*256+offset > bounds.min.x && x*256+offset < bounds.max.x &&
        (y+1)*256 > bounds.min.y && y*256 < bounds.max.y;
    });
    if (!cells.length || cells.some(tile=>!tile.dataset.detail)) return;
    const valid = cells.filter(tile=>tile.dataset.detail!=='missing');
    if (!valid.length) {
      if (current+1 < sources.length) select(current+1);
      else offline();
      return;
    }
    const partial = valid.length < cells.length;
    const coarse = valid.some(tile=>tile.dataset.detail==='overview');
    if (partial) showRegional(); else clearRegion();
    message.textContent = [locationStatus, partial?'部分街道图块暂不可用':coarse?'部分区域显示缓存概略图':''].filter(Boolean).join(' · ');
    retry.hidden = !partial && !coarse;
  }
  function schedule() {clearTimeout(timer); timer = setTimeout(inspect, 60);}
  function select(index) {
    if (street) {street.remove(); street = null;}
    current = index;
    const id = sources[index];
    position(id==='amap'?'domestic':'world');
    message.textContent = preserveViewport ? locationStatus+' · 正在加载街道底图…' : '正在加载街道底图…';
    retry.hidden = true;
    street = streetLayer(id).on('tileload tileerror load', schedule).addTo(map);
    schedule();
  }
  retry.onclick = () => {
    if (restore) {
      map.setView(restore.center, restore.zoom, {animate:false});
      restore = null;
    }
    clearRegion();
    select(0);
  };
  map.on('moveend', () => {if (street) schedule(); else labelRegion();});
  map.once('unload', () => {disposed = true; clearTimeout(timer);});
  select(0);
}
