# Plan de copias de seguridad y continuidad

## Qué se copia

Se copian las bases de datos de reservas y de contabilidad, los documentos compartidos y la
configuración de los servidores. Los portátiles no se copian: lo que haya que conservar se guarda
en los documentos compartidos.

## Frecuencia y conservación

La base de datos de reservas se copia cada seis horas; el resto, una vez al día a las 2:00. Las
copias diarias se guardan 30 días, las mensuales un año y las anuales seis años.

Hay siempre una copia fuera de la oficina y otra desconectada de la red.

## Objetivos de recuperación

El sistema de reservas debe volver en 4 horas y no perder más de 6 horas de datos. La
contabilidad puede tardar 2 días en volver y perder hasta 24 horas de datos.

## Pruebas

Cada trimestre se restaura una copia elegida al azar en un servidor aislado. La última prueba, en
diciembre de 2026, tardó 3 horas y 10 minutos y destapó que faltaba copiar los certificados del
servidor de correo. Ya se copian.

## Si no hay acceso a la oficina

El equipo de operaciones se traslada al centro Estación, que tiene seis puestos reservados. El
resto de la plantilla teletrabaja. La decisión la toma Clara Vega y, si no está localizable,
Bruno Lara.
