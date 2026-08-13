# Formulario interno de AletheIA
## Instructivo para aplicación

Este documento se entrega a quien coordine la aplicación del formulario.
La estructura exacta de las preguntas está en `config/internal_form.yaml`,
que es la única fuente de verdad: si cambia una pregunta, cambia allí, y el
parser queda alineado automáticamente.

---

## Qué es y qué no es

Es una adaptación del cuestionario de Rothwell: **la persona que ocupa el cargo
describe su propio cargo**. No es una evaluación de desempeño ni un test de
competencias. Nadie califica a nadie.

Esa distinción importa porque cambia cómo se interpreta el dato. Cuando alguien
escribe "Automatización con Terraform, criticidad 9", está diciendo *esta
actividad es central para mi rol*, no *soy experto en Terraform*. AletheIA lo
registra como lo primero.

Aplíquelo a quienes ocupan hoy el cargo. Si hay varias personas en el mismo
cargo, aplíquelo a todas: la coincidencia entre ellas es información valiosa —
un ítem que tres de cuatro mencionan pesa distinto a uno que menciona una sola.

---

## Secciones

| Sección | Formato | Notas |
|---|---|---|
| Identificación | correo, nombre, cédula, cargo, oficina, antigüedad | ver aviso de privacidad abajo |
| Nivel de estudios | selección única | Técnico / Tecnólogo / Pregrado / Especialización / Maestría / Doctorado |
| Título obtenido | texto | el nombre formal del programa |
| Años de experiencia total en el área | número | |
| Responsabilidad 1 a 6 | texto + criticidad 1-10 | aquello por lo que **responde** |
| Función 1 a 6 | texto + criticidad 1-10 | aquello que **hace** |
| Habilidad técnica 1 a 6 | texto + criticidad 1-10 | saber hacer con una herramienta o método |
| Conocimiento 1 a 4 | texto + criticidad 1-10 | cuerpos teóricos o de dominio |
| Certificación 1 a 4 | texto | nombre completo y entidad emisora |
| Curso 1 a 4 | texto | nombre completo y plataforma |
| Experiencia laboral 1 a 4 | texto | roles previos en la trayectoria |
| Habilidades blandas | selección múltiple, exactamente 4 | lista cerrada de 15 opciones |

---

## Instrucciones que conviene dar a quien responde

**Función frente a responsabilidad.** Es la confusión más común y la que más
ensucia los datos. La regla práctica: función = *hago*; responsabilidad =
*respondo por*. "Realizar revisión de código" es función. "Garantizar que el
código cumpla los estándares de seguridad" es responsabilidad.

**Un ítem por casilla.** Si escribe "SCRUM, DevOps y CI/CD" en una sola casilla,
el sistema no puede separarlos con seguridad y quedan como un solo ítem. Use
casillas distintas.

**Escriba las certificaciones y cursos con su nombre completo.** "AWS Certified
Solutions Architect – Associate" permite encontrar el temario; "certificación de
AWS" no. Esto importa más de lo que parece: de ese nombre AletheIA deriva
competencias técnicas que la persona probablemente no listó.

**No deje casillas a medias.** Si no tiene una sexta responsabilidad, deje vacías
tanto el texto como la criticidad. Una criticidad sin texto se descarta.

**La criticidad no es autoevaluación.** Es qué tan central es ese ítem para el
cargo. No responda pensando en qué tan bueno es usted haciéndolo.

---

## Aviso de privacidad — importante

El correo, el nombre y la cédula **se usan una sola vez** para generar un
identificador seudónimo y se descartan de inmediato. No se guardan en la base de
datos, no se envían a ningún modelo de lenguaje y no aparecen en ningún reporte.

El identificador es estable: la misma persona en dos aplicaciones distintas del
formulario obtiene el mismo identificador, lo que permite ver evolución sin
guardar quién es. Está salado, así que no puede revertirse por fuerza bruta
—dato relevante porque el espacio de cédulas colombianas es pequeño y un hash
sin sal sería trivialmente reversible.

Si su organización lo prefiere, cambie la sal con `--salt` para que los
identificadores no sean comparables entre despliegues.

---

## Cómo procesarlo

```bash
# probar el circuito completo con datos sintéticos, sin tocar datos reales
python -m aletheia.cli phase2 --synthetic --run

# procesar el formulario real
python -m aletheia.cli phase2 --form data/internal_raw/respuestas.xlsx

# además, buscar el temario de cursos y certificaciones (requiere modelo)
python -m aletheia.cli phase2 --form ... --enrich

# ver el perfil agregado de un cargo
python -m aletheia.cli phase2 --form ... --profile mlops_llmops_engineer
```

El proceso avisa si algún cargo escrito en el formulario no coincide con ninguno
de `config/roles.yaml`. **No adivina**: lo deja marcado como `unmapped` para que
usted agregue el alias correcto y vuelva a correr. Es preferible a compararlo en
silencio contra el cargo equivocado.

---

## Sobre las competencias derivadas

Cuando se usa `--enrich`, AletheIA busca el temario de cada curso y certificación
declarados, y de ahí deriva competencias técnicas.

Estos ítems se marcan aparte, con subtipo `derived_from_credential`, dos citas
—la respuesta del formulario y la página del temario— y un tope de confianza
de 0.60.

La razón de mantenerlos separados: "tengo la certificación X" lo afirmó la
persona; "la certificación X enseña Y" lo publicó el proveedor; "por lo tanto la
persona sabe Y" es **inferencia nuestra**. Presentar la tercera como la primera
significaría defender un plan de desarrollo diciendo "el sistema dice que domina
Kubernetes" y descubrir después que la evidencia era un curso de ocho horas.

Sirven para *sugerir* competencias que la persona no reportó. No deben contarse
como competencia acreditada sin confirmación humana.
