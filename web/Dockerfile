FROM nginx:1.28-alpine
COPY index.html style.css app.js /usr/share/nginx/html/
COPY default.conf.template /etc/nginx/templates/default.conf.template
ENV APP_UPSTREAM=app:8000
