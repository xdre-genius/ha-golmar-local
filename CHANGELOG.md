# Golmar Local — historial de cambios

El historial completo del complemento está en [golmar-local-cloud/CHANGELOG.md](golmar-local-cloud/CHANGELOG.md). Las versiones publicadas también incluyen sus notas en [GitHub Releases](https://github.com/hugorobloximinec/ha-golmar-local/releases).

## 0.4.27

- La integración envía el token de control (`control_token`) en cada petición y en la URL del vídeo; el asistente lo pide y muestra un error si es incorrecto.
- El complemento puede exigir un token y escuchar solo en `127.0.0.1`.

## 0.4.26

- Corrige una posible interrupción del arranque al detectar la IP o los puertos.

## 0.4.25

- Corrige la autenticación de la apertura local cuando se usa un código de la nube ya codificado.
- Añade una opción para una contraseña de apertura independiente.

## 0.4.24

- Evita errores al solicitar la imagen de la cámara cuando todavía no hay una foto guardada.

## 0.4.23

- Vídeo bajo demanda desde la cámara, con preparación temporal desde el botón de despertar.
- Diagnóstico de recepción de audio y espectadores en el estado del complemento.

## 0.4.22

- Corrige el arranque de vídeo con audio activado cuando el monitor no envía sonido.

## 0.4.21

- Corrige el arranque del vídeo sin audio mediante empaquetado MPEG-TS directo.

## 0.4.20

- Añade vídeo continuo opcional, con reconexión automática y varios espectadores.

## 0.4.19

- Evita interrumpir el directo con solicitudes P2P repetidas y activa el vídeo sin audio por defecto.

## 0.4.18

- Corrige la recepción de mensajes MQTT del monitor y la activación del vídeo tras el registro.

## 0.4.17

- Añade una clave de vídeo opcional para la reproducción, corrige el uso del puerto de vídeo y mejora el diagnóstico P2P.

## 0.4.16

- Añade diagnósticos del vídeo local cuando FFmpeg no produce salida.

## 0.4.15

- Añade los historiales de cambios del proyecto y del complemento.

## 0.4.14

- Corrige la espera de FFmpeg al combinar audio y vídeo en directo.

## 0.4.13

- Añade compatibilidad con códigos de autenticación de vídeo emitidos por Golmar.

## 0.4.12–0.4.9

- Mejora los diagnósticos del vídeo local, la conexión CGI y la compatibilidad TLS.

## 0.4.8

- Actualiza el propietario y los enlaces de la integración HACS a `hugorobloximinec`.

## 0.3.2 y 0.3.1

- Incluye los iconos de marca en la integración de Home Assistant.

## 0.3.0

- Añade la entidad de cámara para el vídeo local.

## 0.2.0

- Añade el botón de apertura local en Home Assistant.
