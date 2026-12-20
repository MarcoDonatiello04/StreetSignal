FROM nginx:alpine

ENV BACKEND_URL=http://ca-backend

COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY index.html /usr/share/nginx/html/index.html
COPY css/ /usr/share/nginx/html/css/
COPY js/ /usr/share/nginx/html/js/
COPY manifest.json /usr/share/nginx/html/manifest.json
COPY assets/ /usr/share/nginx/html/assets/

EXPOSE 80
