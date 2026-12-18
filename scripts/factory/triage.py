import argparse
import json
import time
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from pathlib import Path

MODEL = "qwen-pump"
DEMO_PREFIX = "Simulación. No describe una avería actual. "
INSTRUCTIONS = (
    "You triage pump monitoring evidence. Pick the first area a human should investigate. "
    """Reply with one code only.
A = infrastructure outage. The prediction service is down.
B = prediction error. The service works but the prediction FAILS a known reference test.
C = possible pump fault. A reliable prediction detects a leak.
D = no alert. A reliable prediction reports normal operation.
E = insufficient data. Missing measurement, unknown service or unverified version.
Examples:
Offline service, no response -> A
Service OK. Version verified. Reference check FAILED. Expected normal but leak was predicted -> B
Service OK. Version verified. Leak detected. Reference check PASSED -> C
Service OK. Version verified. Normal reading. Reference check PASSED -> D
Service OK but no measurement -> E
Service OK but wrong version -> E"""
)


@dataclass(frozen=True)
class Guidance:
    origin: str
    statements: tuple[str, str]
    next_step: str


GUIDANCE = {
    "A": Guidance(
        "plataforma",
        (
            "El servicio de análisis no está listo. No podemos evaluar la bomba con esta consulta.",
            "La consulta de estado indica que el servicio de predicción no está disponible.",
        ),
        "Comprobar la disponibilidad del servicio y la última respuesta recibida.",
    ),
    "B": Guidance(
        "modelo",
        (
            "La predicción difiere del resultado conocido de la prueba de control.",
            "El servicio respondió, pero su resultado no coincide con el caso de referencia.",
        ),
        "Contrastar la versión del modelo, los datos de entrada y la referencia de la prueba.",
    ),
    "C": Guidance(
        "maquina",
        (
            "La lectura muestra indicios de fuga interna que requieren revisión técnica.",
            "El análisis sugiere una posible fuga interna en la bomba. Falta confirmación técnica.",
        ),
        "Contrastar una lectura reciente con el historial de mantenimiento de la bomba.",
    ),
    "D": Guidance(
        "sin_alerta",
        (
            "No se detectaron indicios de fuga interna durante el ciclo analizado.",
            "En esta lectura el modelo no identificó señales de fuga interna.",
        ),
        "Comprobar la fecha y las condiciones de carga antes de extrapolar el resultado.",
    ),
    "E": Guidance(
        "insuficiente",
        (
            "Faltan datos verificables para evaluar el estado de la bomba.",
            "Con la información disponible no podemos atribuir una causa.",
        ),
        "Verificar la lectura, su fecha y la versión del servicio que la procesó.",
    ),
}


class TriageError(RuntimeError):
    pass


@dataclass(frozen=True)
class Evidence:
    service: str
    same_version: bool | None
    signal: int | None
    reference: int | None
    demo: bool

    def __post_init__(self) -> None:
        if (
            self.service not in ("listo", "no_listo", "desconocido")
            or type(self.demo) is not bool
            or (self.same_version is not None and type(self.same_version) is not bool)
            or any(
                v is not None and (type(v) is not int or v not in (0, 1))
                for v in (self.signal, self.reference)
            )
            or (self.reference is not None and (not self.demo or self.signal is None))
        ):
            raise ValueError("Evidencia de triaje inválida")

    @classmethod
    def from_observer(
        cls, observer: dict, reading: dict | None, reference: int | None = None
    ) -> "Evidence":
        version = observer["referencias_locales"]["versiones"].get("KServe")
        return cls(
            service=observer["estado_servicio"],
            same_version=reading["version"] == version if reading and version else None,
            signal=reading["signal"] if reading else None,
            reference=reference,
            demo=reading["demo"] if reading else False,
        )

    def prompt(self) -> str:
        if self.service == "no_listo":
            return "Prediction service unavailable. No measurement available."
        if self.service != "listo":
            return "Unknown service status. No verified measurement available."
        if self.signal is None:
            return "Service OK. No measurement available."
        if not self.same_version:
            if self.same_version is False:
                return "Service OK but wrong version"
            return "Service OK. No verified measurement available."
        prefix = "Service OK. Version verified. "
        if self.reference is not None and self.signal != self.reference:
            return (
                prefix
                + "Reference check FAILED. "
                + (
                    "Expected normal but leak was predicted."
                    if self.signal
                    else "Expected leak but no leak was detected."
                )
            )
        finding = "Leak detected." if self.signal else "Normal reading."
        return prefix + finding + (" Reference check PASSED." if self.reference is not None else "")

    def supports(self, code: str) -> bool:
        if code == "E":
            return True
        if code == "A":
            return self.service == "no_listo"
        if self.service != "listo" or not self.same_version or self.signal is None:
            return False
        mismatch = self.reference is not None and self.signal != self.reference
        if code == "B":
            return mismatch
        return not mismatch and (code, self.signal) in (("C", 1), ("D", 0))


def _request(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body else None
    try:
        with closing(HTTPConnection("127.0.0.1", 18943, timeout=60 if body else 2)) as client:
            client.request(method, path, data, {"Content-Type": "application/json"})
            response = client.getresponse()
            raw = response.read(16_385)
            if response.status != 200 or len(raw) > 16_384:
                raise TriageError("Respuesta inválida del servidor de triaje")
            result = json.loads(raw)
    except (HTTPException, OSError, ValueError, RecursionError):
        raise TriageError("No se pudo consultar el LLM local") from None
    if not isinstance(result, dict):
        raise TriageError("Respuesta inválida del LLM")
    return result


def _complete(instruction: str, evidence: str, grammar: str) -> str:
    result = _request(
        "POST",
        "/v1/chat/completions",
        {
            "model": MODEL,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": evidence},
            ],
            "grammar": grammar,
            "temperature": 0,
            "max_tokens": 96,
        },
    )
    try:
        (choice,) = result["choices"]
        message = choice["message"]
        if (
            result["model"] == MODEL
            and choice["finish_reason"] == "stop"
            and message["role"] == "assistant"
            and isinstance(message["content"], str)
        ):
            return message["content"]
    except (TypeError, KeyError, ValueError):
        pass
    raise TriageError("El LLM no devolvió una respuesta completa")


def diagnose(evidence: Evidence) -> dict:
    facts = evidence.prompt()
    code = _complete(INSTRUCTIONS, facts, "root ::= [ABCDE]")
    if not evidence.supports(code):
        raise TriageError("La evidencia no respalda la clasificación del LLM")
    guidance = GUIDANCE[code]
    statement = _complete(
        "Selecciona la explicación más clara para el cliente. No des instrucciones de operación.",
        facts,
        "root ::= " + " | ".join(json.dumps(s, ensure_ascii=False) for s in guidance.statements),
    )
    if statement not in guidance.statements:
        raise TriageError("Borrador fuera del vocabulario permitido")
    prefix = DEMO_PREFIX if evidence.demo else ""
    return {
        "origen_a_revisar": guidance.origin,
        "borrador_cliente": prefix + statement,
        "siguiente_paso": guidance.next_step,
        "requiere_revision_humana": True,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Triaje aislado del observador")
    parser.add_argument("--cases", required=True, type=Path)
    cases = json.loads(parser.parse_args().cases.read_text())
    if not isinstance(cases, list) or not 1 <= len(cases) <= 12:
        raise ValueError("Lote de triaje inválido")
    inputs = [Evidence(**case) for case in cases]
    for _ in range(60):
        try:
            if _request("GET", "/health").get("status") == "ok":
                break
        except TriageError:
            pass
        time.sleep(1)
    else:
        raise TriageError("El LLM no está listo")
    answers = []
    for index, item in enumerate(inputs, start=1):
        try:
            answers.append(diagnose(item))
        except TriageError as exc:
            raise SystemExit(f"Caso {index}. {exc}") from None
    print(json.dumps(answers, ensure_ascii=False))


if __name__ == "__main__":
    main()
