
FROM nginx:stable-alpine

RUN apk upgrade --no-cache

COPY index.html style.css app.js /usr/share/nginx/html/
COPY default.conf.template /etc/nginx/templates/default.conf.template
COPY nginx.conf /etc/nginx/nginx.conf

ENV APP_UPSTREAM=app:8000
ENV NGINX_ENVSUBST_OUTPUT_DIR=/tmp/nginx-conf
ENV NGINX_ENVSUBST_FILTER=^APP_UPSTREAM$

USER nginx

EXPOSE 8080

ENTRYPOINT ["/bin/sh", "-c", "mkdir -p /tmp/nginx-conf && envsubst '${APP_UPSTREAM}' < /etc/nginx/templates/default.conf.template > /tmp/nginx-conf/default.conf && exec nginx -g 'daemon off;'"]
