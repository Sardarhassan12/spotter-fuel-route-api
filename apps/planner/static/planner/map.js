// Draws the route, numbered stops and any gaps from the JSON embedded by the server.
// Every label is set with textContent: station names come from the price file.
(function () {
  "use strict";

  const data = JSON.parse(document.getElementById("map-data").textContent);
  const map = L.map("map", { attributionControl: true });
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: "&copy; OpenStreetMap contributors",
  }).addTo(map);

  const latLngs = data.route.map(([lng, lat]) => [lat, lng]);
  const line = L.polyline(latLngs, { color: "#0b5cad", weight: 4 }).addTo(map);
  map.fitBounds(line.getBounds(), { padding: [24, 24] });

  function icon(text, extraClass) {
    const element = document.createElement("div");
    element.className = "stop-icon" + (extraClass ? " " + extraClass : "");
    element.textContent = text;
    return L.divIcon({ html: element, className: "", iconSize: [24, 24], iconAnchor: [12, 12] });
  }

  function popup(lines) {
    const element = document.createElement("div");
    lines.forEach((text, index) => {
      const row = document.createElement(index === 0 ? "strong" : "div");
      row.textContent = text;
      element.appendChild(row);
    });
    return element;
  }

  if (latLngs.length) {
    L.marker(latLngs[0], { icon: icon("A", "end-icon") })
      .bindPopup(popup(["Start", data.start]))
      .addTo(map);
    L.marker(latLngs[latLngs.length - 1], { icon: icon("B", "end-icon") })
      .bindPopup(popup(["Finish", data.finish]))
      .addTo(map);
  }

  data.stops.forEach((stop) => {
    const where = stop.estimated
      ? "Mile " + stop.mile + ", no listed station reachable"
      : "Mile " + stop.mile + ", " + stop.distance + " mi off route";
    const cost = stop.gallons + " gal at $" + stop.price + " = $" + stop.cost;
    L.marker([stop.lat, stop.lng], {
      icon: icon(String(stop.sequence), stop.estimated ? "estimated-icon" : ""),
    })
      .bindPopup(popup([stop.name, stop.place, where, stop.estimated ? cost + " (estimate)" : cost]))
      .addTo(map);
  });

  data.gaps.forEach((gap) => {
    const from = [gap.from_point[1], gap.from_point[0]];
    const to = [gap.to_point[1], gap.to_point[0]];
    L.polyline([from, to], { color: "#9b1c1c", weight: 6, opacity: 0.6, dashArray: "8 8" })
      .bindPopup(
        popup(["No listed station reachable", "Mile " + gap.from_mile + " to " + gap.to_mile])
      )
      .addTo(map);
  });
})();
