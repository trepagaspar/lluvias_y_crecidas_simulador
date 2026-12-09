# Auditoria Hidro-Topografica QGIS sobre FABDEM 30 m

- **Region:** Gran Santa Fe (1040x857 px, celda ~25.55x30.0 m)
- **Cota referencia crecida 19/01/1998 (Parana SF 5,89 m INA):** `14.09 m IGN`
- **Umbral critico crestas principales:** `15.50 m IGN`

## 1. Perfiles de Defensas sobre FABDEM 30 m

### Tramos configurados en `config/defensas.json`

| Tramo | Tipologia | Long. (km) | Cota nom. (m) | Crest 3x3 min/med/max (m) | Muestras < 14,09 m | Muestras < nom-1,5 m |
|---|---|---:|---:|---:|---:|---:|
| Defensa Oeste — RN A007 Circunvalación Oeste y Av. Constitución | consolidada | 18.85 | 17.80 | 12.60 / 16.36 / 20.66 | 98 | 358 |
| Anillo Defensivo Colastiné Sur | consolidada | 2.14 | 16.40 | 14.40 / 16.34 / 17.08 | 0 | 7 |
| Cierre Sur-Oeste Anillo La Costa (La Guardia) | consolidada | 2.81 | 17.20 | 14.42 / 15.57 / 17.81 | 0 | 71 |
| Sector extramuros sin defensa — Vuelta del Paraguayo | sin_defensa | 1.68 | - | 12.21 / 12.67 / 13.95 | 72 | 0 |
| Sector extramuros sin defensa — Camino a La Boca | sin_defensa | 1.83 | - | 12.20 / 15.89 / 17.89 | 15 | 0 |
| Defensa Este Norte — Guadalupe y Costanera Oeste (IDESF) | consolidada | 7.40 | 17.00 | 14.52 / 16.47 / 23.00 | 0 | 88 |
| Defensa Este Sur — Puerto, Av. 27 de Febrero y Parque del Sur (IDESF) | consolidada | 4.76 | 17.00 | 10.50 / 16.85 / 21.85 | 12 | 62 |
| Defensa Costera Santo Tomé — Margen Derecha Salado (IDESF) | consolidada | 3.85 | 16.50 | 13.42 / 15.43 / 17.25 | 18 | 56 |
| Extensión Norte Defensa Oeste — Cierre Recreo Sur (IDESF) | consolidada | 1.59 | 17.80 | 18.18 / 18.43 / 20.30 | 0 | 0 |
| Cierre Sur Defensa Oeste — Varadero Sarsotti (IDESF) | consolidada | 1.99 | 17.20 | 13.62 / 14.74 / 16.51 | 14 | 74 |
| Extensión NE Defensa La Costa — San José del Rincón (IDESF) | consolidada | 2.22 | 17.20 | 15.37 / 18.67 / 22.42 | 0 | 1 |

### Sectores oficiales IDESF (`saguas_defensas.png`)

| Sector | Pixeles | FABDEM min / med / p90 (m) | Crest 3x3 med (m) | Px crest < 14,09 m | Px crest < 15,50 m |
|---|---:|---:|---:|---:|---:|
| La Guardia / Colastine Norte / Rincon | 3800 | 10.50 / 15.31 / 17.50 | 15.72 | 95 | 1588 |
| Defensa Oeste (RN A007 / Salado) | 2384 | 11.00 / 15.22 / 18.41 | 16.09 | 287 | 1080 |
| Defensa Este (Costanera / Puerto / Sur) | 1168 | 10.50 / 15.62 / 17.77 | 16.88 | 19 | 293 |
| Alto Verde | 869 | 10.77 / 15.32 / 16.40 | 15.70 | 20 | 340 |
| Santo Tome (Oeste Salado) | 460 | 11.00 / 14.23 / 16.38 | 15.17 | 84 | 258 |
| El Pozo / UNL | 391 | 12.40 / 16.15 / 17.04 | 16.76 | 2 | 18 |
| Colastine Sur | 227 | 9.00 / 15.31 / 16.33 | 15.97 | 2 | 61 |

### Capa unificada sin superposiciones (`qgis/capas_auxiliares/defensas_unificadas.geojson`)
- Tramos modelo (`defensas.json`): **11** + Anillos insulares no duplicados: **3**.
- Segmentos IDESF faltantes vectorizados por esqueleto: **4** (**1.69 km**, Defensa Este / Santo Tome / Rincón NE).
- Todo representado como una **unica linea roja unificada** en QGIS (`consolidada` + `oficial_idesf_pendiente`) y discontinua roja clara (`sin_defensa`).

## 2. Microcuencas de Aporte por Estacion de Bombeo Fija (14 estaciones)

| Codigo | Estacion | Caudal (m3/s) | Area (ha) | Q esp. (m3/s/km2) | Cap. (mm/h) | Evac. 100 mm (h) | Z min/med (m) | Sink max (m) | Hogares / Sin cloaca |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| EB5 | Estación de Bombeo N.º 5 (Norte / Las Flores) | 17.40 | 1853.4 | 0.94 | 3.38 | 29.6 | 13.50 / 18.48 | 4.45 | 8,292 / 7,642 |
| EB-CS | Estación de Bombeo Colastiné Sur | 3.50 | 170.9 | 2.05 | 7.37 | 13.6 | 11.00 / 13.18 | 1.97 | 45 / 43 |
| EB2 | Estación de Bombeo N.º 2 (Villa del Parque) | 8.50 | 403.0 | 2.11 | 7.59 | 13.2 | 11.43 / 18.39 | 0.61 | 12,645 / 982 |
| EB6 | Estación de Bombeo N.º 6 (Noroeste / Loyola) | 6.50 | 167.8 | 3.87 | 13.95 | 7.2 | 14.02 / 17.31 | 2.43 | 785 / 734 |
| EB-LG | Estación de Bombeo La Guardia | 4.00 | 59.6 | 6.71 | 24.15 | 4.1 | 11.00 / 13.12 | 1.47 | 58 / 57 |
| EB3 | Estación de Bombeo N.º 3 (Barranquitas / Oeste) | 11.50 | 153.4 | 7.50 | 26.99 | 3.7 | 12.04 / 16.93 | 1.74 | 2,006 / 1,794 |
| EB0-S | Estación de Bombeo Varadero Sarsotti / Sur | 7.50 | 98.8 | 7.59 | 27.33 | 3.7 | 14.09 / 16.33 | 0.39 | 2,287 / 132 |
| EB1-S | Estación de Bombeo Oeste Sur (Arenales) | 6.00 | 61.2 | 9.81 | 35.31 | 2.8 | 10.94 / 15.06 | 2.00 | 1,706 / 298 |
| EB-PS | Estación de Bombeo Parque del Sur | 8.00 | 54.7 | 14.62 | 52.62 | 1.9 | 10.00 / 17.92 | 2.34 | 896 / 24 |
| EB1 | Estación de Bombeo N.º 1 (Santa Rosa de Lima) | 9.50 | 46.3 | 20.52 | 73.87 | 1.4 | 12.88 / 14.91 | 0.02 | 1,430 / 211 |
| EB0 | Estación de Bombeo N.º 0 (Centenario / Canal Tacca) | 10.00 | 30.7 | 32.61 | 117.41 | 0.9 | 13.30 / 15.09 | 0.39 | 70 / 62 |
| EB-AV | Estación de Bombeo Alto Verde (Casco Defendido) | 4.50 | 9.9 | 45.51 | 163.83 | 0.6 | 14.85 / 15.51 | 0.00 | 309 / 287 |
| EB4 | Estación de Bombeo N.º 4 (Hipódromo / Oeste Norte) | 9.00 | 0.7 | 1304.60 | 4696.55 | 0.0 | 12.68 / 12.84 | 0.00 | 0 / 0 |
| EB-EP | Estación de Bombeo Barrio El Pozo / UNL | 5.50 | 0.2 | 2391.76 | 8610.34 | 0.0 | 15.70 / 15.71 | 0.63 | 0 / 0 |

## 3. Auditoria de Reservorios Pluviales (`reservorios_santa_fe.geojson`)

- **Poligonos auditados:** 24 | **Superficie total:** 144.37 ha
- **Volumen de regulacion nominal (prof. util ~1,20 m):** `1.73 hm3` (`2.89 hm3` a 2,00 m).

| ID | Reservorio | Area geom. (ha) | Area cfg (ha) | Vol. nom. (hm3) | Vol. 2 m (hm3) | FABDEM min / med / p90 (m) |
|---|---|---:|---:|---:|---:|---:|
| 1 | Reservorio / Cuenco #1 | 1.38 | 1.37 | 0.017 | 0.028 | 16.35 / 17.22 / 17.83 |
| 2 | Reservorio / Cuenco #2 | 2.83 | 2.82 | 0.034 | 0.057 | 16.31 / 17.43 / 17.80 |
| 3 | Reservorio / Cuenco #3 | 1.15 | 1.15 | 0.014 | 0.023 | 14.52 / 16.58 / 16.94 |
| 4 | Reservorio / Cuenco #4 | 32.34 | 32.29 | 0.388 | 0.647 | 13.50 / 14.22 / 15.61 |
| 5 | Reservorio / Cuenco #5 | 9.63 | 9.62 | 0.116 | 0.193 | 15.00 / 16.97 / 17.24 |
| 6 | Reservorio / Cuenco #6 | 9.02 | 9.01 | 0.108 | 0.180 | 16.35 / 16.85 / 17.07 |
| 7 | Reservorio / Cuenco #7 | 8.26 | 8.24 | 0.099 | 0.165 | 15.70 / 15.98 / 16.44 |
| 8 | Reservorio / Cuenco #8 | 1.38 | 1.37 | 0.017 | 0.028 | 17.48 / 17.55 / 17.77 |
| 9 | Reservorio / Cuenco #9 | 2.29 | 2.29 | 0.028 | 0.046 | 17.12 / 17.79 / 17.88 |
| 10 | Reservorio / Cuenco #10 | 26.30 | 26.26 | 0.316 | 0.526 | 14.02 / 16.11 / 17.38 |
| 11 | Reservorio / Cuenco #11 | 2.06 | 2.06 | 0.025 | 0.041 | 15.57 / 16.49 / 16.99 |
| 12 | Reservorio / Cuenco #12 | 1.53 | 1.53 | 0.018 | 0.031 | 13.93 / 14.30 / 14.71 |
| 13 | Reservorio / Cuenco #13 | 3.28 | 3.28 | 0.039 | 0.066 | 11.11 / 11.54 / 12.36 |
| 14 | Reservorio / Cuenco #14 | 3.21 | 3.21 | 0.039 | 0.064 | 13.47 / 13.70 / 13.92 |
| 15 | Reservorio / Cuenco #15 | 6.11 | 6.11 | 0.073 | 0.122 | 11.00 / 11.56 / 13.87 |
| 16 | Reservorio / Cuenco #16 | 2.14 | 2.14 | 0.026 | 0.043 | 13.30 / 13.73 / 14.74 |
| 17 | Reservorio / Cuenco #17 | 1.68 | 1.68 | 0.020 | 0.034 | 13.36 / 14.16 / 15.12 |
| 18 | Reservorio / Cuenco #18 | 15.05 | 15.04 | 0.181 | 0.301 | 10.00 / 10.06 / 16.33 |
| 19 | Reservorio / Cuenco #19 | 1.60 | 1.6 | 0.019 | 0.032 | 14.52 / 14.74 / 15.91 |
| 20 | Reservorio / Cuenco #20 | 1.07 | 1.07 | 0.013 | 0.021 | 14.77 / 15.04 / 15.29 |
| 21 | Reservorio / Cuenco #21 | 1.30 | 1.3 | 0.016 | 0.026 | 15.53 / 15.85 / 16.09 |
| 22 | Reservorio / Cuenco #22 | 1.68 | 1.68 | 0.020 | 0.034 | 13.57 / 14.47 / 15.51 |
| 23 | Reservorio / Cuenco #23 | 4.89 | 4.89 | 0.059 | 0.098 | 11.31 / 14.36 / 14.79 |
| 24 | Reservorio / Cuenco #24 | 4.20 | 4.2 | 0.050 | 0.084 | 14.46 / 14.88 / 15.45 |

## 4. Depresiones Cerradas y Bajos Urbanos (`depresiones_fabdem.tif`)

- Bajos > 0,20 m: **5300.9 ha** | > 0,50 m: **3189.9 ha** | > 1,00 m: **1820.9 ha** (max global: `4.45 m`).

| Barrio / Referencia | DEM centro (m) | DEM min 3x3 (m) | Sink centro (m) | Sink max 3x3 (m) |
|---|---:|---:|---:|---:|
| Parque del Sur / Reservorio | 10.00 | 10.00 | 2.34 | 2.34 |
| Reservorios Oeste | 14.89 | 14.53 | 1.57 | 1.93 |
| Relleno Sanitario | 16.28 | 16.05 | 0.26 | 0.49 |
| Reservorio Norte | 14.97 | 14.32 | 0.00 | 0.42 |
| Parque Federal | 18.49 | 18.36 | 0.00 | 0.09 |
| Laguna Setúbal | 10.50 | 10.50 | 0.00 | 0.00 |
| Río Salado | 12.24 | 12.12 | 0.00 | 0.00 |
| La Boca (Alto Verde) | 13.05 | 10.50 | 0.00 | 0.00 |
| Barranquitas | 14.37 | 14.28 | 0.00 | 0.00 |
| Santa Rosa de Lima | 14.52 | 14.47 | 0.00 | 0.00 |
| Barrio Centenario | 15.57 | 15.51 | 0.00 | 0.00 |
| Alto Verde | 15.90 | 15.79 | 0.00 | 0.00 |
| Puerto / Diques | 16.21 | 15.94 | 0.00 | 0.00 |
| San José del Rincón | 17.25 | 17.16 | 0.00 | 0.00 |
| El Pozo | 17.33 | 17.05 | 0.00 | 0.00 |
