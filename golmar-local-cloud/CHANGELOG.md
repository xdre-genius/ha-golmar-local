# Changelog

## 0.4.27

- Añade `control_token`: secreto opcional exigido en cada petición de la API de control (puerto 8099), por cabecera `Authorization: Bearer`, `X-Golmar-Token` o `?token=`.
- Añade `control_bind` para escuchar solo en `127.0.0.1` y ocultar la API de la red local.
- La API enruta solo por la ruta; el descubrimiento entrega el token a la integración.

## 0.4.26

- Evita que la detección de la IP y los puertos interrumpa el arranque por SIGPIPE.

## 0.4.25

- Usa el código de autenticación del dispositivo para abrir la puerta cuando está configurado.
- Evita aplicar SHA-256 dos veces a códigos ya codificados y admite una contraseña de apertura independiente.
- Conecta directamente con el CGI local y añade pruebas de construcción de la solicitud.

## 0.4.23

- Inicia el directo al abrir la cámara y lo detiene cuando ya no hay espectadores.
- El botón de despertar prepara una sesión temporal durante `wake_seconds`.
- Comparte esa sesión con la cámara y muestra la antigüedad del último audio recibido en `/status`.

## 0.4.22

- Mantiene la entrada de audio de FFmpeg activa con silencio cuando el monitor no envía audio.
- Ajusta la detección de pistas para que el vídeo arranque sin esperar audio.

## 0.4.21

- Genera el flujo MPEG-TS de vídeo directamente al recibir un fotograma clave, evitando bloqueos de FFmpeg al arrancar.
- Muestra el estado de audio en `/status`.

## 0.4.20

- Añade `video_always_on` para mantener una sesión de vídeo activa sin espectadores y reconectarla si se corta.
- Comparte la sesión entre varios espectadores y mantiene el envío de paquetes de mantenimiento durante esperas de red.
- Expone el estado de vídeo y la antigüedad de la última salida en `/status`.

## 0.4.19

- Evita reenviar solicitudes P2P mientras llegan fotogramas, reduciendo las interrupciones del directo.
- Desactiva el audio por defecto para que su ausencia no impida iniciar el vídeo. Se puede activar en la configuración.

## 0.4.18

- Corrige la recepción de mensajes MQTT divididos o agrupados y las respuestas a suscripciones múltiples.
- Espera al registro del monitor antes de solicitar el vídeo y atiende las solicitudes de activación sin esperar al siguiente mensaje.

## 0.4.17

- Permite usar una clave de vídeo de 32 bytes obtenida desde la cuenta Golmar, evitando la consulta CGI cuando se configura.
- Aplica el puerto de vídeo configurado a la conexión real de reproducción.
- Registra el resultado y la disponibilidad de candidatos de conexión P2P sin exponer claves ni identificadores de sesión.

## 0.4.16

- Añade diagnósticos seguros de paquetes, fotogramas y FFmpeg cuando el vídeo no produce salida.

## 0.4.15

- Añade este historial de cambios a la ficha del complemento en Home Assistant.

## 0.4.14

- Evita que FFmpeg se quede esperando indefinidamente al combinar audio y vídeo en directo. La corrección se probó con entradas sintéticas.

## 0.4.13

- Añade la opción `video_auth_code` para códigos de autenticación de Golmar.
- Incluye una herramienta local opcional para obtener el código desde la nube de Golmar.
- Detiene los reintentos cuando el monitor rechaza la autenticación.

## 0.4.12

- Añade detalles de diagnóstico cuando el CGI no devuelve la clave de vídeo y admite respuestas `streamKey`.

## 0.4.11

- Conecta el CGI de vídeo directamente por la red local y mejora los mensajes de errores de conexión.

## 0.4.10

- Distingue las conexiones cerradas antes de TLS y mejora el diagnóstico de vídeo.
- Evita registrar contenido sensible de los mensajes MQTT.

## 0.4.9

- Mejora la compatibilidad con TLS 1.2 y la generación de certificados de descubrimiento.
- Conserva una copia del par anterior cuando migra certificados generados por el complemento.

## 0.4.7

- Hace accesibles los datos en `data/` de la carpeta de configuración del complemento.
- Guarda el certificado y la clave en `ssl/golmar_local_cloud/` y migra los existentes.
- Permite regenerar el par TLS al borrar ambos archivos y reiniciar.

## 0.4.6

- Envía el aviso del timbre a Home Assistant mediante un webhook.

## 0.4.5

- Reduce el tiempo de arranque del vídeo HLS mediante el reenvío de cabeceras MPEG-TS.

## 0.4.4

- Añade la redirección del almacén de imágenes del fabricante para las fotos de llamada.

## 0.4.3

- Ajusta las marcas de tiempo al combinar el audio con el vídeo en directo.

## 0.4.2

- Envía las cabeceras HTTP del vídeo antes de esperar al monitor.

## 0.4.1

- Corrige un bloqueo que podía impedir nuevas sesiones de vídeo.

## 0.4.0

- Incorpora el audio G.711 del monitor al vídeo en directo.

## 0.3.3

- Limita la reescritura de `serverHost` al estado deseado del dispositivo.

## 0.3.0

- Añade vídeo local bajo demanda mediante el puerto 34567 y una salida MPEG-TS.

## 0.2.0

- Añade la apertura local mediante el CGI del monitor.
