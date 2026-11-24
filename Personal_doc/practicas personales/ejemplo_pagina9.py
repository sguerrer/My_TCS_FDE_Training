# Ejemplo de la página 9: hablar con Claude usando la Messages API
# Ejecuta:  python ejemplo_pagina9.py
# Requisito: tener la variable de entorno ANTHROPIC_API_KEY configurada.

import anthropic

client = anthropic.Anthropic()  # lee la clave de ANTHROPIC_API_KEY

# ============================================================
# 🔧 ZONA PARA MODIFICAR — cambia estos valores y vuelve a ejecutar
# ============================================================

MODELO = "claude-sonnet-5-5"

# Prueba con 500 y luego con 20 -> verás stop_reason = "max_tokens"
MAX_TOKENS = 500

# Las "reglas del juego". Cámbialo por ej. a: "Responde solo como un pirata."
SYSTEM = "Eres un agente de soporte de la tienda X. Responde en español, breve."

# Si pones aquí un texto (ej. ["FIN"]) y en el SYSTEM pides que escriba "FIN",
# verás stop_reason = "stop_sequence". Déjalo en [] para no usarlo.
STOP_SEQUENCES = []

# La conversación: una LISTA de mensajes que se manda COMPLETA en cada petición.
# Claude no "recuerda" nada: solo sabe lo que va en esta lista.
# Prueba: borra los 2 primeros mensajes y verás que Claude ya no sabe qué pedido es.
# Prueba: haz que el primer mensaje sea "assistant" -> la API da error (regla de examen).
MENSAJES = [
    {"role": "user", "content": "¿Dónde está mi pedido 123?"},
    {"role": "assistant", "content": "Tu pedido 123 llega el jueves."},
    {"role": "user", "content": "¿Y lo puedo cambiar de dirección?"},
]

# ============================================================

parametros = dict(
    model=MODELO,
    max_tokens=MAX_TOKENS,
    system=SYSTEM,
    messages=MENSAJES,
)
if STOP_SEQUENCES:
    parametros["stop_sequences"] = STOP_SEQUENCES

try:
    respuesta = client.messages.create(**parametros)
except anthropic.BadRequestError as e:
    print("❌ La API rechazó la petición:", e.message)
    raise SystemExit(1)

print("=== Respuesta de Claude ===")
print(respuesta.content[0].text)

print("\n=== ¿Por qué se detuvo? ===")
print("stop_reason:", respuesta.stop_reason)
explicacion = {
    "end_turn": "Terminó normalmente -> muestra la respuesta.",
    "max_tokens": "Se quedó sin espacio, respuesta CORTADA -> sube MAX_TOKENS.",
    "stop_sequence": f"Encontró tu texto de paro: {respuesta.stop_sequence!r}",
    "tool_use": "Quiere usar una herramienta (lo verás en agentes).",
}
print("->", explicacion.get(respuesta.stop_reason, "otro motivo"))

print("\n=== Consumo de tokens ===")
print("entrada:", respuesta.usage.input_tokens, "| salida:", respuesta.usage.output_tokens)
