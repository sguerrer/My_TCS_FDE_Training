# Cómo funciona mi clasificador de reclamos médicos (FDE Use Case)

> Explicación sencilla del ejercicio `06_FDE_Use_Case`: qué problema resuelve, cómo decide y cómo sé que funciona.

---

## 1. El problema, en una frase

Una aseguradora de salud ("Meridian") recibe reclamos médicos en un archivo Excel/CSV **desordenado**. Personas revisan cada reclamo a mano, tardan **12–15 minutos** cada uno y a veces se equivocan: pagan cosas que no debían pagar o pagan **dos veces** el mismo reclamo.

**Mi trabajo:** un programa que lea ese archivo, lo limpie y decida automáticamente a qué "bandeja" va cada reclamo.

```mermaid
flowchart LR
    A["📄 Archivo desordenado<br/>(12 reclamos)"] --> B["🤖 Mi programa<br/>(limpia + decide)"]
    B --> C["📦 Archivo limpio<br/>cada reclamo con su bandeja<br/>y el motivo"]
```

---

## 2. ¿Qué tenía de "desordenado" el archivo?

Es como recibir formularios llenados por personas distintas, cada una a su manera:

| Problema | Ejemplo | Por qué importa |
|---|---|---|
| Fechas escritas de 3 formas | `2026-10-12`, `12/10/2026`, `16-Oct-2026` | El sistema de pagos solo entiende una |
| Número de póliza mal escrito | `pol8821` en vez de `POL-8821` | Parece otra póliza |
| Póliza vacía | (en blanco) | No sabemos quién paga |
| Montos con o sin decimales | `42500` vs `42500.00` | Esconde duplicados |
| Información importante solo en notas | "falta resumen de alta", "pre-autorización PA-9912" | La máquina tiene que "leer" la nota |

---

## 3. El camino de cada reclamo (paso a paso)

Imagina una **fila de control en un aeropuerto**: cada reclamo pasa por varios puestos y, en cuanto uno lo detiene, ya no sigue.

```mermaid
flowchart TD
    S(["Llega un reclamo"]) --> L["🧹 Paso 1: Limpiar<br/>fecha → AAAA-MM-DD<br/>póliza → POL-XXXX<br/>monto → número"]
    L --> G1{"¿Tiene póliza válida,<br/>fecha y monto legibles?"}
    G1 -- No --> E1["🟥 INTAKE_ERROR<br/>Bandeja: corregir datos"]
    G1 -- Sí --> G2{"¿Ya vimos este mismo<br/>reclamo antes?"}
    G2 -- Sí --> E2["🗄️ DUPLICATE<br/>Bandeja: archivo"]
    G2 -- No --> G3{"¿Monto mayor a<br/>₹1,00,000?"}
    G3 -- Sí --> E3["👩‍⚖️ SENIOR_REVIEW<br/>Bandeja: ajustador senior"]
    G3 -- No --> T["📋 Reglas según el plan<br/>Silver / Gold / Bronze"]
```

**Lo importante:** los controles de seguridad van **primero**. Un reclamo sin póliza o duplicado nunca llega a la parte de "pagar".

---

## 4. Cómo descubre un duplicado escondido

Este fue el caso más interesante. Estos dos reclamos **parecen distintos**, pero son el mismo:

```mermaid
flowchart LR
    subgraph Antes["Tal como llegaron"]
        A1["CLM-1001<br/>POL-8821<br/>2026-10-12<br/>42500.00"]
        A2["CLM-1002<br/>pol8821<br/>12/10/2026<br/>42500"]
    end
    subgraph Despues["Después de limpiar"]
        B1["POL-8821 · Aarav Sharma<br/>2026-10-12 · 42500.0"]
        B2["POL-8821 · Aarav Sharma<br/>2026-10-12 · 42500.0"]
    end
    A1 --> B1
    A2 --> B2
    B1 -. "¡idénticos!" .- B2
    B2 --> D["🗄️ CLM-1002 = DUPLICATE"]
```

La "huella" de un reclamo es: **póliza + nombre + fecha + monto**. Si dos reclamos tienen la misma huella **después de limpiarlos**, el segundo es duplicado. El sistema viejo **no** los detectaba y los habría pagado dos veces.

---

## 5. Las reglas de cada plan

Hay tres planes de seguro, cada uno con sus reglas:

```mermaid
flowchart TD
    P{"¿Qué plan es?"}
    P -- "🥈 Silver<br/>POL-8821" --> S{"¿Hospitalizado?"}
    S -- Sí --> S1{"¿Trae resumen<br/>de alta?"}
    S1 -- Sí --> OK1["✅ PAGAR"]
    S1 -- No --> W1["📨 Pedir documentos"]
    S -- "No (ambulatorio)" --> S2{"¿Menos de ₹25,000?"}
    S2 -- Sí --> OK2["✅ PAGAR"]
    S2 -- No --> R1["👩‍⚖️ Revisión humana"]

    P -- "🥇 Gold<br/>POL-9044" --> G{"¿Tiene pre-autorización<br/>PA-XXXX?"}
    G -- No --> W2["📨 Pedir documentos"]
    G -- Sí --> G2{"¿Hasta ₹50,000?"}
    G2 -- Sí --> OK3["✅ PAGAR"]
    G2 -- No --> R2["👩‍⚖️ Revisión humana"]

    P -- "🥉 Bronze<br/>POL-7712" --> B{"¿Proveedor fuera<br/>de la red?"}
    B -- Sí --> F["🕵️ Revisión de fraude (SIU)"]
    B -- No --> OK4["✅ PAGAR"]
```

### Mi regla de oro: "en caso de duda, que lo vea una persona"

Las reglas del cliente tenían **huecos**, casos que no decían qué hacer. Por ejemplo, un Gold de ₹70,000 con pre-autorización. En todos esos casos decidí mandarlo a **revisión humana**, nunca a pago automático. Es mejor demorar un pago que pagar algo indebido. Esos huecos quedaron anotados como preguntas para el cliente.

---

## 6. ¿Cómo leo las notas del ajustador?

El programa busca palabras clave, pero con cuidado de no confundirse:

| La nota dice… | El programa entiende… |
|---|---|
| "**missing** discharge summary" | ❌ falta el resumen de alta |
| "discharge summary **attached**" | ✅ sí trae el resumen |
| "pre-auth **PA-9912**" | ✅ tiene pre-autorización |
| "**missing** pre-authorization ID" | ❌ no tiene pre-autorización |
| "out of network" / "provider mismatch" | 🚩 proveedor fuera de la red |

Ojo: las dos primeras frases contienen las mismas palabras ("discharge summary"). Por eso no basta con buscar la palabra: hay que ver si dice *missing* o *attached*.

---

## 7. Los 12 reclamos y a dónde fue cada uno

```mermaid
pie showData
    title "¿A dónde fue cada reclamo?"
    "✅ Pago automático" : 4
    "📨 Pedir documentos" : 2
    "👩‍⚖️ Revisión senior" : 2
    "🗄️ Duplicado" : 2
    "🕵️ Fraude (SIU)" : 1
    "🟥 Error de datos" : 1
```

| Reclamo | Resultado | Por qué |
|---|---|---|
| CLM-1001 | 📨 Pedir docs | Silver hospitalizado sin resumen de alta |
| CLM-1002 | 🗄️ Duplicado | Es el mismo que CLM-1001 |
| CLM-1003 | 👩‍⚖️ Senior | ₹1,85,000 > límite de ₹1,00,000 |
| CLM-1004 | 🟥 Error | No tiene número de póliza |
| CLM-1005 | 🕵️ Fraude | Bronze, proveedor fuera de la red |
| CLM-1006 | ✅ Pagar | Gold ₹12,400 con pre-autorización |
| CLM-1007 | ✅ Pagar | Silver ambulatorio ₹18,500 |
| CLM-1008 | 📨 Pedir docs | Gold sin pre-autorización |
| CLM-1009 | ✅ Pagar | Bronze dentro de la red |
| CLM-1010 | ✅ Pagar | Silver hospitalizado con resumen de alta |
| CLM-1011 | 👩‍⚖️ Senior | ₹1,00,001: **1 rupia** sobre el límite |
| CLM-1012 | 🗄️ Duplicado | Es el mismo que CLM-1005 |

---

## 8. ¿Cómo sé que funciona?

Los expertos del cliente me dieron un **"examen con respuestas"** (`golden_ground_truth.csv`), donde dicen a dónde debería ir cada reclamo. Mi programa hace el examen y otro programa lo califica.

```mermaid
flowchart LR
    A["🤖 Respuestas de<br/>mi programa"] --> C{"⚖️ Calificador<br/>cowork_evaluate.py"}
    B["📝 Respuestas de<br/>los expertos"] --> C
    C --> R["📊 Reporte<br/>generated_evaluation_report.md"]
```

### Resultado: sistema viejo vs. mi programa

| | Sistema viejo | Mi programa | Meta |
|---|:---:|:---:|:---:|
| Aciertos | 8 de 12 (67%) | **12 de 12 (100%)** | ≥ 98% |
| Pagos que NO debían hacerse | **2** 😱 | **0** | 0 |
| Duplicados detectados | 0 de 2 | **2 de 2** | 2 de 2 |

Los 2 pagos indebidos del sistema viejo eran:
- **CLM-1004:** lo habría pagado sin saber a qué póliza cobrarlo.
- **CLM-1011:** lo habría pagado aunque superaba el límite por 1 rupia.

Además dejé **14 pruebas automáticas** (`tests/`). Si alguien cambia una regla mañana y rompe algo, las pruebas fallan y avisan antes de que llegue a producción.

---

## 9. Lo que entregué, como lo haría un FDE de verdad

Un Forward Deployed Engineer no solo escribe código: también habla con el cliente y le deja todo listo para que lo use solo.

```mermaid
flowchart LR
    F1["🔍 1. Investigar<br/>discovery_audit"] --> F2["🛠️ 2. Construir<br/>triage_pipeline.py"]
    F2 --> F3["⚖️ 3. Medir<br/>evaluation_report"]
    F3 --> F4["✍️ 4. Firmar<br/>poc_signoff_brief"]
    F4 --> F5["🤝 5. Entregar<br/>runbook + memo"]
```

| Documento | Para quién | Qué dice |
|---|---|---|
| `generated_discovery_audit.md` | Equipo técnico | Todos los problemas encontrados en los datos |
| `generated_evaluation_report.md` | Todos | La calificación detallada, reclamo por reclamo |
| `generated_poc_signoff_brief.md` | El jefe (VP de Operaciones) | "Funciona, estos son los números, firme aquí" |
| `generated_operator_runbook.md` | Operadores del día a día | Cómo correrlo y qué hacer con cada bandeja |
| `generated_product_feedback_memo.md` | Mi empresa (producto) | "Esto lo hacemos a mano en cada cliente; deberíamos tenerlo de fábrica" |

---

## 10. Para correrlo yo misma

```bash
cd 06_FDE_Use_Case
python scripts/cowork_triage_pipeline.py     # 1. clasifica los 12 reclamos
python scripts/cowork_evaluate.py            # 2. califica y genera el reporte
python -m unittest discover -s tests -v      # 3. corre las 14 pruebas
```

### Resumen en 3 ideas
1. **Primero limpiar, después comparar.** Así aparecen los duplicados escondidos.
2. **Primero la seguridad, después el pago.** Los controles van antes que las reglas de pago.
3. **En caso de duda, una persona decide.** La máquina solo paga lo que las reglas permiten claramente.
