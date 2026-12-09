# Santa Fe 3D — Simulador de Lluvias, Crecidas y Bombeo

Mapa interactivo en 3D para observar de manera clara y didáctica cómo escurre el agua de lluvia en el Gran Santa Fe, qué ocurre cuando crecen los ríos Paraná y Salado, y cómo actúan los terraplenes de defensa, los reservorios y las 75 estaciones de bombeo.

---

## Qué permite explorar

* **Escurrimiento de lluvias en la ciudad:** permite probar lluvias suaves, fuertes o extremas, cambiar cuánto duran y ver hacia qué sectores bajos corre el agua.
* **Crecidas del Paraná y del Salado:** conecta con las alturas actuales informadas por el INA (Puerto Santa Fe, Santo Tomé y Recreo Ruta 70) y permite simular crecidas para ver qué zonas quedan protegidas por las defensas y cuáles están fuera del anillo (costa, bañados e islas).
* **Reservorios y estaciones de bombeo:** muestra las 24 lagunas de retención (reservorios) donde se junta el agua de lluvia y qué pasa cuando las 75 bombas municipales (14 estaciones fijas y 61 móviles) están encendidas o apagadas.
* **Desagüe cloacal opcional (Censo 2022):** incluye una capa **opcional** (apagada al iniciar) que muestra el porcentaje de hogares sin red cloacal (pozo ciego o cámara séptica) en los 566 radios censales, para cruzar dónde se acumula agua con posibles problemas sanitarios.
* **Escala y alcance del mapa de alturas:** el relieve base tiene cuadrados (píxeles) de **30 metros**. Por eso sirve muy bien para entender cómo drena cada barrio y dónde están los grandes bajos, aunque no distingue el ancho individual de una calle o un cordón cuneta.

---

## Cómo abrirlo en tu computadora

```powershell
# Levantar el visor en el navegador local (http://localhost:8000)
python -m http.server 8000

# Generar un único archivo portable que abre con doble clic sin internet (dist/visor_offline.html)
python scripts/build_offline.py

# Correr las pruebas automáticas del proyecto
python -m unittest discover -s tests -v
```

## Aviso importante

Herramienta didáctica y orientativa basada en un modelo de terreno de 30 metros, datos abiertos de ríos (INA), clima (Open-Meteo), infraestructura (OSM / IDESF) y Censo 2022 (INDEC). No reemplaza estudios hidráulicos calle por calle ni las alertas oficiales de Protección Civil, INA o Prefectura Naval Argentina.
