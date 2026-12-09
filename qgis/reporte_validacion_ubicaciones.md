# Validacion de Ubicaciones: Estaciones de Bombeo Fijas y Puntos Criticos Empiricos

- **Generado (UTC):** `2026-12-01 15:07:12Z`
- **Modo ejecutado:** `Offline (Auditoria geometrica interna + enlaces de inspeccion)`
- **Estaciones fijas auditadas:** 14 | **Puntos criticos empiricos:** 5
- **Inconsistencias internas `geometry` vs `properties.lon/lat` (>1 m) en todo el inventario (75 puntos):** **15**

## 1. Hallazgo Critico Interno: Desfasaje `geometry.coordinates` vs `properties.lon/lat`

En `datos/vectores/estaciones_bombeo_aprox.geojson` y `qgis/capas_auxiliares/estaciones_bombeo_enriquecidas.geojson`, los campos de atributo `properties.lon` / `properties.lat` quedaron desactualizados respecto de `geometry.coordinates` (y `u/v`) en **15 puntos** (9 de ellos estaciones fijas):

| Codigo | Tipo | Estacion | `geometry` (lat, lon) | `properties` (lat, lon) | Desfasaje |
|---|---|---|---|---|---:|
| `EB4` | fija | Estación de Bombeo N.º 4 (Hipódromo / Oeste Norte) | `-31.60744, -60.73674` | `-31.61223, -60.73791` | **543.8 m** |
| `EB-LG` | fija | Estación de Bombeo La Guardia | `-31.64414, -60.64907` | `-31.64628, -60.65094` | **296.8 m** |
| `EB-CS` | fija | Estación de Bombeo Colastiné Sur | `-31.66383, -60.61670` | `-31.66317, -60.61382` | **282.9 m** |
| `M-55` | movil | Movil #55 (Alto Verde) | `-31.66842, -60.70572` | `-31.67043, -60.70499` | **233.5 m** |
| `M-54` | movil | Movil #54 (Oeste / Defensa Salado) | `-31.66761, -60.73809` | `-31.66850, -60.73980` | **188.6 m** |
| `EB0-S` | fija | Estación de Bombeo Varadero Sarsotti / Sur | `-31.67220, -60.72892` | `-31.67340, -60.73014` | **176.9 m** |
| `M-8` | movil | Movil #8 (Este / Costanera - Guadalupe) | `-31.59287, -60.67740` | `-31.59163, -60.67639` | **167.8 m** |
| `M-4` | movil | Movil #4 (Noroeste / Reservorios) | `-31.57507, -60.75374` | `-31.57518, -60.75495` | **115.6 m** |
| `M-40` | movil | Movil #40 (Puerto / Sur) | `-31.65169, -60.70410` | `-31.65190, -60.70291` | **115.6 m** |
| `EB3` | fija | Estación de Bombeo N.º 3 (Barranquitas / Oeste) | `-31.61635, -60.72730` | `-31.61648, -60.72790` | **58.2 m** |
| `EB1` | fija | Estación de Bombeo N.º 1 (Santa Rosa de Lima) | `-31.63793, -60.73432` | `-31.63745, -60.73442` | **54.0 m** |
| `EB-PS` | fija | Estación de Bombeo Parque del Sur | `-31.66680, -60.71247` | `-31.66683, -60.71197` | **47.4 m** |
| `M-41` | movil | Movil #41 (Puerto / Sur) | `-31.65007, -60.69844` | `-31.64995, -60.69888` | **44.0 m** |
| `EB6` | fija | Estación de Bombeo N.º 6 (Noroeste / Loyola) | `-31.58397, -60.75401` | `-31.58408, -60.75427` | **27.6 m** |
| `EB2` | fija | Estación de Bombeo N.º 2 (Villa del Parque) | `-31.63038, -60.73162` | `-31.63057, -60.73159` | **21.9 m** |

## 2. Estaciones de Bombeo Fijas (14)

| Codigo | Estacion | Sector | Cota FABDEM | Coord. `geometry` | Desf. attr | Inspeccion satelital |
|---|---|---|---:|---|---:|---|
| `EB5` | Estación de Bombeo N.º 5 (Norte / Las Flores) | Noroeste / Reservorios | 15.91 m | `-31.57279, -60.75482` | 0.0 m | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.572788,-60.754820) |
| `EB6` | Estación de Bombeo N.º 6 (Noroeste / Loyola) | Noroeste / Reservorios | 14.8 m | `-31.58397, -60.75401` | **27.6 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.583971,-60.754008) |
| `EB4` | Estación de Bombeo N.º 4 (Hipódromo / Oeste Norte) | Oeste / Defensa Salado | 12.73 m | `-31.60744, -60.73674` | **543.8 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.607444,-60.736744) |
| `EB3` | Estación de Bombeo N.º 3 (Barranquitas / Oeste) | Oeste / Defensa Salado | 12.89 m | `-31.61635, -60.72730` | **58.2 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.616348,-60.727302) |
| `EB2` | Estación de Bombeo N.º 2 (Villa del Parque) | Oeste / Defensa Salado | 13.44 m | `-31.63038, -60.73162` | **21.9 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.630378,-60.731619) |
| `EB1` | Estación de Bombeo N.º 1 (Santa Rosa de Lima) | Oeste / Defensa Salado | 13.17 m | `-31.63793, -60.73432` | **54.0 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.637933,-60.734316) |
| `EB-EP` | Estación de Bombeo Barrio El Pozo / UNL | El Pozo / RN 168 | 12.29 m | `-31.64351, -60.67103` | 0.0 m | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.643512,-60.671026) |
| `EB-LG` | Estación de Bombeo La Guardia | La Guardia / Colastiné / Rincón | 12.61 m | `-31.64414, -60.64907` | **296.8 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.644139,-60.649074) |
| `EB1-S` | Estación de Bombeo Oeste Sur (Arenales) | Oeste / Defensa Salado | 13.49 m | `-31.64910, -60.74161` | 0.0 m | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.649102,-60.741614) |
| `EB0` | Estación de Bombeo N.º 0 (Centenario / Canal Tacca) | Oeste / Defensa Salado | 13.41 m | `-31.66035, -60.73944` | 0.0 m | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.660352,-60.739438) |
| `EB-AV` | Estación de Bombeo Alto Verde (Casco Defendido) | Alto Verde | 15.74 m | `-31.66248, -60.69989` | 0.0 m | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.662478,-60.699895) |
| `EB-CS` | Estación de Bombeo Colastiné Sur | Colastiné Sur (Anillo Defendido) | 13.13 m | `-31.66383, -60.61670` | **282.9 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.663835,-60.616703) |
| `EB-PS` | Estación de Bombeo Parque del Sur | Puerto / Sur | 12.77 m | `-31.66680, -60.71247` | **47.4 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.666803,-60.712466) |
| `EB0-S` | Estación de Bombeo Varadero Sarsotti / Sur | Oeste / Defensa Salado | 13.53 m | `-31.67220, -60.72892` | **176.9 m** | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.672199,-60.728921) |

## 3. Puntos Criticos Empiricos (5)

| ID | Nombre | Umbral | Coord. | Dentro BBOX | Inspeccion satelital |
|---|---|---|---|---|---|
| `alto_verde_la_boca_acceso` | Camino a La Boca (Alto Verde) | parana_santa_fe >= 5.7 m | `-31.68600, -60.68450` | Si | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.686000,-60.684500) |
| `vuelta_del_paraguayo` | Vuelta del Paraguayo (ribera este) | parana_santa_fe >= 5.3 m | `-31.64850, -60.66400` | Si | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.648500,-60.664000) |
| `salado_banados_oeste` | Bañados del Salado (margen externa Oeste) | salado_santo_tome >= 4.7 m | `-31.63500, -60.74480` | Si | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.635000,-60.744800) |
| `cuenca_suroeste_santa_rosa` | Subcuenca Suroeste (Santa Rosa de Lima) | lluvia >= 80 mm | `-31.64350, -60.73350` | Si | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.643500,-60.733500) |
| `corredor_noroeste_loyola` | Corredor Noroeste (Loyola / Los Troncos) | lluvia >= 90 mm | `-31.57650, -60.74200` | Si | [Abrir en Google Maps](https://www.google.com/maps/search/?api=1&query=-31.576500,-60.742000) |
