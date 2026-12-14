// Recorrido guiado de 6 pasos en lenguaje claro y didáctico (sin tecnicismos ni emojis).
import { fmtNum } from "./format.js";

export function createStorySteps({ cfg, liveState, sim, renderer, actions }) {
  return [
    {
      title: "1/6 · Una ciudad entre dos ríos",
      text: "Santa Fe está rodeada por el río Salado al oeste y el sistema de la laguna Setúbal y el río Paraná al este. El centro y el este están sobre terrenos más altos, mientras que el oeste, el sur y la costa son zonas bajas protegidas por terraplenes de defensa. Tip de navegación: mantené apretada la ruedita del mouse (o click derecho) para girar e inclinar la vista 3D dentro del mapa, arrastrá con click izquierdo para desplazarte y girá la ruedita para acercar o alejar.",
      action: () => {
        renderer.setPreset("cap2");
        actions.setIdesfMode?.("off");
        actions.setNaturalPaths?.(false);
        actions.setSocioLayer?.(false);
        actions.resetAll();
      },
    },
    {
      title: "2/6 · ¿Hacia dónde corre el agua cuando llueve?",
      text: "El agua de lluvia siempre busca los terrenos más bajos: en gran parte de la ciudad corre hacia los bajos del oeste y del noroeste por calles, zanjas y desagües entubados (líneas azules). Como el mapa usa cuadrados de terreno de 30 metros, muestra hacia qué barrios va el agua en general y no el detalle fino de cada cuadra.",
      action: () => {
        actions.setIdesfMode?.("off");
        actions.setSocioLayer?.(false);
        actions.setNaturalPaths?.(true);
        renderer.flyTo(-60.732, -31.578, -0.45, 0.58, 9.2);
      },
    },
    {
      title: "3/6 · Reservorios y 75 equipos de bombeo",
      text: "Como los barrios bajos están cerrados por terraplenes para que no entre el río, el agua de lluvia no puede salir sola. Primero se junta en grandes lagunas de retención —los reservorios, marcados en turquesa— y desde ahí 14 estaciones fijas y 61 bombas móviles la sacan hacia el río.",
      action: () => {
        actions.setIdesfMode?.("off");
        actions.setNaturalPaths?.(false);
        actions.setSocioLayer?.(false);
        renderer.setPreset("res");
        actions.applyCustomScenario({
          rain: 90,
          dur: 2.0,
          parana: cfg.PARANA_NORMAL,
          salado: cfg.SALADO_NORMAL,
          drainMode: "partial",
          runRain: true,
        });
      },
    },
    {
      getTitle: () =>
        `4/6 · Los ríos hoy (${fmtNum(liveState.parana, 2)} / ${fmtNum(liveState.salado, 2)} m) y las crecidas pasadas`,
      getText: () =>
        `Hoy el Paraná mide ${fmtNum(liveState.parana, 2)} m (alerta en 5,30 m) y el Salado ${fmtNum(liveState.salado, 2)} m (alerta en 4,70 m). Las líneas rosadas marcan hasta dónde llegó el agua en grandes crecidas registradas entre 1973 y 2003: muestran cómo los bañados e islas de afuera reciben la crecida mientras las defensas resguardan la ciudad.`,
      action: () => {
        actions.setNaturalPaths?.(false);
        actions.setSocioLayer?.(false);
        renderer.setPreset("costa");
        actions.applyCustomScenario({
          rain: 0,
          dur: 2.0,
          parana: liveState.parana,
          salado: liveState.salado,
          drainMode: "partial",
          settleRiverSubsteps: 270,
        });
        actions.setIdesfMode?.("hist");
      },
    },
    {
      title: "5/6 · Lluvia fuerte con el río alto",
      text: "Si llueven 120 mm cuando los ríos ya están crecidos (6,50 m), hay que cerrar las compuertas para que el río no se meta en los barrios. Entonces el agua de lluvia no puede salir sola por desnivel, los desagües se llenan rápido y sacar el agua depende casi por completo de las bombas.",
      action: () => {
        actions.setIdesfMode?.("off");
        actions.setNaturalPaths?.(false);
        actions.setSocioLayer?.(false);
        renderer.setPreset("cap2");
        actions.applyCustomScenario({
          rain: 120,
          dur: 2.5,
          parana: 6.5,
          salado: 6.5,
          drainMode: "saturated",
          stormProfile: "convective",
          preRunSubsteps: 225,
        });
      },
    },
    {
      title: "6/6 · Capa opcional: % sin desagüe a red pública",
      text: "Si activás en «Capas» la opción de desagüe a red pública (Censo 2022), cada radio censal se colorea según el porcentaje de hogares sin conexión. Es un promedio de varias manzanas (adentro puede haber cuadras con red y otras sin red) y ayuda a ver dónde el agua acumulada suma riesgo sanitario.",
      action: () => {
        actions.setIdesfMode?.("off");
        actions.setNaturalPaths?.(false);
        actions.setSocioLayer?.(true, "deficit");
        renderer.flyTo(-60.718, -31.612, -0.52, 0.56, 8.8);
      },
    },
  ];
}
