import {e} from './ui.js';

const SCALE_METERS = 500;
const BADGE_WIDTH = 40;
const BADGE_HEIGHT = 24;
const labelsOverlap = (a, b) => a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
const markerOffsets = [[0,0]];
for (let side = 1; side <= 3; side++) {
  for (let x = -side; x <= side; x++) {
    for (let y = -side; y <= side; y++) {
      if (Math.max(Math.abs(x),Math.abs(y)) === side) markerOffsets.push([x * (BADGE_WIDTH+3), y * (BADGE_HEIGHT+3)]);
    }
  }
}
markerOffsets.sort(([ax,ay],[bx,by]) => ax*ax+ay*ay - bx*bx-by*by);

function placeBadges(badges, width, height) {
  const occupied = [];
  for (const badge of badges) {
    const {x,y} = badge.point;
    [badge.dx,badge.dy] = x < 0 || x > width || y < 0 || y > height ? [0,0] : markerOffsets.find(([dx,dy]) => {
      const box = {left:x+dx-BADGE_WIDTH/2, right:x+dx+BADGE_WIDTH/2,
        top:y+dy-BADGE_HEIGHT/2, bottom:y+dy+BADGE_HEIGHT/2};
      return box.left >= 1 && box.right <= width-1 && box.top >= 1 && box.bottom <= height-1 &&
        !occupied.some(other => labelsOverlap(box,other));
    }) ?? [0,0];
    badge.x = x + badge.dx;
    badge.y = y + badge.dy;
    occupied.push({left:badge.x-BADGE_WIDTH/2, right:badge.x+BADGE_WIDTH/2,
      top:badge.y-BADGE_HEIGHT/2, bottom:badge.y+BADGE_HEIGHT/2});
  }
  return occupied;
}

export function itineraryIcon(place, color) {
  return L.divIcon({
    className: 'itinerary-pin',
    iconSize: [BADGE_WIDTH, BADGE_HEIGHT],
    html: `<span class="itinerary-pin-leader" aria-hidden="true"></span><div class="itinerary-pin-content"><span class="itinerary-pin-name" aria-hidden="true">${e(place.name)}</span><span class="itinerary-pin-number${color}">${e(place.number)}</span></div>`
  });
}

export function itineraryMapControls(map, markers, activeId) {
  const scale = L.control({position:'bottomleft'});
  const ruler = document.createElement('div');
  ruler.className = 'itinerary-scale';
  ruler.innerHTML = '<span>500 m</span><span class="itinerary-scale-rule" aria-hidden="true"></span>';
  const rule = ruler.lastElementChild;
  scale.onAdd = () => ruler;
  scale.addTo(map);

  let frame;
  function update() {
    frame = undefined;
    const {x:width, y:height} = map.getSize();
    if (!width || !height) return;
    const middle = [width / 2, height / 2];
    const meters = map.distance(map.containerPointToLatLng(middle),
      map.containerPointToLatLng([middle[0] + 100, middle[1]]));
    const scaleWidth = SCALE_METERS * 100 / meters;
    const available = Math.max(1, width - 26);
    rule.style.width = Math.min(scaleWidth, available) + 'px';
    ruler.toggleAttribute('data-continues', scaleWidth > available);
    ruler.title = scaleWidth > available ? '500 米超过当前地图宽度' : '地图比例尺 · 500 米';

    const badges = [];
    for (const [id, marker] of markers) {
      const element = marker.getElement();
      if (!element) continue;
      const point = map.latLngToContainerPoint(marker.getLatLng());
      badges.push({id,element,point,labelWidth:element.querySelector('.itinerary-pin-name').offsetWidth});
    }

    // Fan nearby badges out with a leader back to each exact point.
    const badgeBounds = placeBadges(badges,width,height);
    const occupied = [...badgeBounds];
    // Keep label text legible, prioritizing the selected place.
    badges.sort((a,b) => Number(b.id === activeId()) - Number(a.id === activeId()));
    for (const {id, element, point, x, y, dx, dy, labelWidth} of badges) {
      let rise = 0;
      let visible = false;
      for (; rise <= 42; rise += 21) {
        const bottom = y - BADGE_HEIGHT / 2 - 4 - rise;
        const bounds = {left:x-labelWidth/2-2, right:x+labelWidth/2+2, top:bottom-20, bottom};
        if (bounds.left < 3 || bounds.right > width - 3 || bounds.top < 3 || bounds.bottom > height) continue;
        if (occupied.some(other => labelsOverlap(bounds, other))) continue;
        occupied.push(bounds);
        visible = true;
        break;
      }
      element.style.setProperty('--pin-x', dx + 'px');
      element.style.setProperty('--pin-y', dy + 'px');
      element.style.setProperty('--pin-leader-length', Math.hypot(dx,dy) + 'px');
      element.style.setProperty('--pin-leader-angle', Math.atan2(dy,dx) + 'rad');
      const anchorIsCovered = badgeBounds.some(box =>
        point.x > box.left && point.x < box.right && point.y > box.top && point.y < box.bottom);
      element.toggleAttribute('data-shifted', Boolean(dx || dy) && !anchorIsCovered);
      element.style.setProperty('--label-rise', (visible ? rise : 0) + 'px');
      element.toggleAttribute('data-crowded', !visible);
      element.toggleAttribute('data-selected', id === activeId());
    }
  }

  function refresh() {
    if (frame === undefined) frame = requestAnimationFrame(update);
  }
  map.on('moveend zoomend resize', refresh);
  map.once('unload', () => cancelAnimationFrame(frame));
  refresh();
  return refresh;
}

export function itineraryDetailZoom(map, position) {
  const baseline = 15;
  const pixel = map.project(position, baseline);
  const sample = map.unproject(pixel.add([120, 0]), baseline);
  const zoom = Math.round(baseline + Math.log2(map.distance(position, sample) / SCALE_METERS));
  return Math.min(map.getMaxZoom(), Math.max(13, zoom));
}
