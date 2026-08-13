> **Salida de ejemplo.** Generada por una corrida completa de la fase 3 sobre
> **datos internos sinteticos** (15 respuestas, 5 cargos). Los nombres de la
> organizacion se han sustituido por un marcador generico. No contiene datos de
> ninguna persona real: el formulario interno reemplaza los identificadores por
> un `person_id` seudonimo antes de que nada llegue a la base.
>
> Reproducible con:
> `python -m aletheia.cli phase3 --context "sector, tamano, etapa de madurez"`

---

**Informe para el Comité de Gestión Humana**

---

### 1. Mapa de capacidades por cargo (interno vs. externo)

Este mapa es una referencia de consulta. Para cada cargo y dimensión, se listan las capacidades declaradas internamente y las que tienen respaldo del estándar ocupacional externo. No es una lectura corrida, sino un insumo para identificar dónde el consenso interno coincide o difiere del mercado.

**AI/ML Research Scientist** 
- Títulos académicos: internos como TensorFlow Developer Certificate, CS231n, Doctorado en Ciencias de la Computación; externos como Licenciatura, Doctorado, Maestría. 
- Competencias conductuales: internas como Resolución de problemas, Adaptabilidad, Liderazgo; externas como Intellectual Curiosity, Innovation. 
- Competencias técnicas: internas con criticidad, por ejemplo Diseño experimental (crit=9), Programación en Python (crit=8); externas como Conocimiento de Computadoras y Electrónica. 
- Funciones: internas con criticidad, por ejemplo Diseñar y ejecutar experimentos (crit=7); externas como Analizar problemas. 
- Responsabilidades: internas con criticidad, por ejemplo Garantizar rigor metodológico (crit=6); externas como Tomar decisiones. 
- Experiencia laboral: internas como Investigador junior; sin perfil externo para esta dimensión.

**AI Safety & Red Teaming Specialist** 
- Títulos académicos: internos como CEH, OSCP; sin perfil externo para esta dimensión. 
- Competencias conductuales: internas como Integridad, Liderazgo; sin perfil externo. 
- Competencias técnicas: internas con criticidad, por ejemplo Análisis de vulnerabilidades (crit=9); sin perfil externo. 
- Funciones: internas con criticidad, por ejemplo Mantener catálogo de ataques (crit=10); sin perfil externo. 
- Responsabilidades: internas con criticidad, por ejemplo Responder por detección de fallos (crit=9); sin perfil externo. 
- Experiencia laboral: internas como Pentester junior; sin perfil externo.

**Chief AI Officer (CAIO) / VP de IA** 
- Títulos académicos: internos como AIGP, Programa ejecutivo; sin perfil externo. 
- Competencias conductuales: internas como Capacidad de coordinación, Liderazgo; sin perfil externo. 
- Competencias técnicas: internas con criticidad, por ejemplo Análisis financiero (crit=8), Gestión de portafolio (crit=9); sin perfil externo. 
- Funciones: internas con criticidad, por ejemplo Priorizar portafolio (crit=6); sin perfil externo. 
- Responsabilidades: internas con criticidad, por ejemplo Liderar equipo de dirección técnica (crit=9); sin perfil externo. 
- Experiencia laboral: internas como Director de tecnología; sin perfil externo.

**Data Engineer para IA** 
- Títulos académicos: internos como Databricks Certified, Google Professional; externos como Licenciatura, Maestría. 
- Competencias conductuales: internas como Aprendizaje continuo, Integridad; externas como Atención al detalle, Confiabilidad. 
- Competencias técnicas: internas con criticidad, por ejemplo Construcción de pipelines con Airflow (crit=10), Dominio de SQL (crit=7); externas como Programación, Resolución de problemas complejos. 
- Funciones: internas con criticidad, por ejemplo Diseñar y mantener pipelines (crit=8); externas como Adquirir conjuntos de datos. 
- Responsabilidades: internas con criticidad, por ejemplo Definir estándares de modelado (crit=7); externas como Tomar decisiones. 
- Experiencia laboral: internas como Desarrollador de ETL; sin perfil externo.

**MLOps / LLMOps Engineer** 
- Títulos académicos: internos como CKA, Fundamentos de observabilidad; sin perfil externo. 
- Competencias conductuales: internas como Liderazgo, Resolución de problemas; externas como Atención al detalle, Confiabilidad. 
- Competencias técnicas: internas con criticidad, por ejemplo Orquestación con Kubernetes (crit=9), Automatización con Terraform (crit=10); externas como Programación, Docker. 
- Funciones: internas con criticidad, por ejemplo Automatizar pruebas de regresión (crit=6); externas como Fortalecer prácticas de prueba. 
- Responsabilidades: internas con criticidad, por ejemplo Garantizar disponibilidad de modelos (crit=10); externas como Supervisar pipeline de modelos. 
- Experiencia laboral: internas como Ingeniero DevOps; sin perfil externo.

---

### 2. Rutas de movilidad

A partir de los ítems compartidos entre cargos, se identifican rutas de carrera reales basadas en la coincidencia de capacidades. Los ítems compartidos son la base para la movilidad lateral o ascendente.

- **Integridad** aparece en 5 cargos (AI/ML Research Scientist, AI Safety & Red Teaming Specialist, Chief AI Officer (CAIO) / VP de IA, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Toma de decisiones** en 5 cargos (mismos). 
- **Especialización** en 4 cargos (AI/ML Research Scientist, AI Safety & Red Teaming Specialist, Chief AI Officer (CAIO) / VP de IA, Data Engineer para IA). 
- **Resolución de problemas** en 4 cargos (AI/ML Research Scientist, Chief AI Officer (CAIO) / VP de IA, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Adaptabilidad** en 4 cargos (AI/ML Research Scientist, AI Safety & Red Teaming Specialist, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Liderazgo** en 4 cargos (AI/ML Research Scientist, AI Safety & Red Teaming Specialist, Chief AI Officer (CAIO) / VP de IA, MLOps / LLMOps Engineer). 
- **Trabajo en equipo** en 4 cargos (AI/ML Research Scientist, AI Safety & Red Teaming Specialist, Chief AI Officer (CAIO) / VP de IA, MLOps / LLMOps Engineer). 
- **Capacidad de coordinación** en 4 cargos (AI/ML Research Scientist, Chief AI Officer (CAIO) / VP de IA, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Comunicación efectiva** en 4 cargos (AI/ML Research Scientist, AI Safety & Red Teaming Specialist, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Doctorado** en 4 cargos (AI Safety & Red Teaming Specialist, Chief AI Officer (CAIO) / VP de IA, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Ingeniería de Sistemas** en 3 cargos (AI Safety & Red Teaming Specialist, Data Engineer para IA, MLOps / LLMOps Engineer). 
- **Pensamiento crítico** en 3 cargos (AI Safety & Red Teaming Specialist, Chief AI Officer (CAIO) / VP de IA, MLOps / LLMOps Engineer). 
- Otros ítems compartidos en 2 cargos: Doctorado en Ciencias de la Computación, Maestría, Gestión del tiempo, Orientación al cliente, Aprendizaje continuo, Orientación a los resultados, Pregrado.

Estas coincidencias sugieren que la movilidad entre cargos es viable cuando se comparten estos ítems. Por ejemplo, un AI/ML Research Scientist y un MLOps Engineer comparten Resolución de problemas, Adaptabilidad, Liderazgo, Trabajo en equipo, Capacidad de coordinación, Comunicación efectiva, lo que facilita una transición.

---

### 3. Perfil de desarrollo por cargo

Para cada cargo, se listan las capacidades que exige (con su criticidad) y las que exigen los cargos adyacentes (según las rutas de movilidad). Esto indica qué falta para moverse de un cargo a otro.

- **AI/ML Research Scientist**: exige Diseño experimental (crit=9), Programación en Python (crit=8), Aprendizaje profundo (crit=6), entre otros. Para moverse a MLOps, necesitaría adquirir Orquestación con Kubernetes (crit=9) y Automatización con Terraform (crit=10), que no están en su perfil actual.

- **AI Safety & Red Teaming Specialist**: exige Análisis de vulnerabilidades (crit=9), Técnicas de prompt injection (crit=9), Normativa de protección de datos (crit=10). Para moverse a CAIO, necesitaría Gestión de portafolio (crit=9) y Estrategia corporativa (crit=8).

- **Chief AI Officer (CAIO) / VP de IA**: exige Análisis financiero (crit=8), Gestión de portafolio (crit=9), Gobierno de IA (crit=10). Para moverse a otro cargo, no hay ruta clara, pero comparte Liderazgo y Toma de decisiones con todos.

- **Data Engineer para IA**: exige Construcción de pipelines con Airflow (crit=10), Dominio de SQL (crit=7), Manejo de Apache Spark (crit=10). Para moverse a MLOps, necesitaría Orquestación con Kubernetes (crit=9) y Observabilidad (crit=7).

- **MLOps / LLMOps Engineer**: exige Orquestación con Kubernetes (crit=9), Automatización con Terraform (crit=10), Observabilidad (crit=7). Para moverse a Data Engineer, necesitaría Construcción de pipelines con Airflow (crit=10) y Modelado dimensional (crit=6).

---

### 4. Temario de formación priorizado

Según el análisis de ítems compartidos, todos los candidatos a formación aparecen en un solo cargo, por lo que la decisión es **COMPRAR externa** para cada uno. No hay ítems que justifiquen formación interna (0 de 56). La lista completa de ítems con su criticidad y decisión es la siguiente (se muestra un extracto representativo):

- Implementar baselines y ablaciones (crit=10.0) – COMPRAR externa 
- Análisis estadístico de resultados (crit=10.0) – COMPRAR externa 
- Velar por el cumplimiento de los acuerdos de nivel de servicio (crit=10.0) – COMPRAR externa 
- Documentar vulnerabilidades y proponer mitigaciones (crit=9.5) – COMPRAR externa 
- Construir y mantener pipelines de entrenamiento y despliegue (crit=9.5) – COMPRAR externa 
- Responder ante la junta por la estrategia de IA (crit=9.3) – COMPRAR externa 
- Programación en Python (crit=9.0) – COMPRAR externa 
- Mantener el catálogo de ataques conocidos (crit=9.0) – COMPRAR externa 
- Representar a la organización ante entes reguladores (crit=9.0) – COMPRAR externa 
- Gestión de portafolio (crit=9.0) – COMPRAR externa 
- Automatización con Terraform (crit=9.0) – COMPRAR externa 
-... (el resto de la lista sigue el mismo patrón)

---

### 5. Banco de criterios de selección

Los criterios que cuentan con doble respaldo (interno + estándar ocupacional) son:

- Integridad (5 cargos, 6 personas) 
- Adaptabilidad (4 cargos, 7 personas) 
- Liderazgo (4 cargos, 7 personas) 
- Trabajo en equipo (4 cargos, 5 personas) 
- Pensamiento crítico (3 cargos, 4 personas) 
- Innovación (1 cargo, 1 persona) 

Estos son los únicos criterios que pueden usarse como filtro de selección con respaldo del estándar ocupacional. Los demás criterios provienen solo del consenso interno y no tienen contraparte externa.

---

### 6. Alertas de dependencia

Se identifican capacidades críticas que dependen de una sola persona. Es necesario formar respaldos y documentar el conocimiento asociado:

- **Experiencia** (crit=10.0) en Chief AI Officer (CAIO) / VP de IA – 1 sola persona 
- **Velar por el cumplimiento de los acuerdos de nivel de servicio** (crit=10.0) en MLOps / LLMOps Engineer – 1 sola persona 
- **Representar a la organización ante entes reguladores** (crit=9.0) en Chief AI Officer (CAIO) / VP de IA – 1 sola persona 
- **Manejo avanzado de PyTorch** (crit=8.0) en AI/ML Research Scientist – 1 sola persona 

---

### 7. Vacíos de información

- No existe un documento de estrategia que permita contrastar si la capacidad interna respalda lo que la dirección declaró. El informe compara contra el mercado, no contra el plan. 
- No hay perfil externo (fase 1) para los cargos de AI Safety & Red Teaming Specialist y Chief AI Officer (CAIO) / VP de IA, lo que limita la comparación con el estándar ocupacional en todas sus dimensiones.