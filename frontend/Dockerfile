FROM node:22-alpine
WORKDIR /app
COPY package.json ./
RUN npm install --package-lock=false
COPY . .
EXPOSE 5173
CMD ["npm", "run", "dev", "--", "--port", "5173", "--strictPort"]
