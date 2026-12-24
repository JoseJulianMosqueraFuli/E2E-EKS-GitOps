### Objetivo

Evaluar si ponderar las clases reduce el número de fugas omitidas por el modelo de la bomba.

### Archivos editables

products/pump-leak/model.yaml

### Criterios de aceptación

Probar class_weight balanced sin cambiar la partición cronológica, las entradas ni los umbrales.
Comparar F1, sensibilidad y precisión del candidato y del campeón en los mismos ciclos históricos.
Verificar las señales 0 y 1 por HTTP. Una repetición que exija 0,01 de mejora adicional debe
ser rechazada y conservar el campeón. Si la sensibilidad empata, informar el empate.

### Verificación

make test-products
