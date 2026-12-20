# syntax=docker/dockerfile:1
FROM golang:1.26-alpine AS media
RUN cat /etc/alpine-release && apk add --no-cache build-base nasm pkgconf xz curl
RUN apk add --no-cache bash
WORKDIR /build
# Retain the exact corresponding sources and build recipe with the GPL binaries.
COPY Dockerfile /licenses/Dockerfile
RUN curl -fsSL --retry 4 --retry-all-errors --max-time 150 https://deb.debian.org/debian/pool/main/x/x264/x264_0.164.3108+git31e19f9.orig.tar.gz -o /licenses/x264.tar.gz && \
    echo '41606cb8e788a7f8c4514290646d4ba5c7bc68d9e1ccd1a73f446a90546913eb  /licenses/x264.tar.gz' | sha256sum -c - && \
    mkdir x264 && tar xzf /licenses/x264.tar.gz -C x264 --strip-components=1 && cd x264 && cp COPYING /licenses/x264-COPYING && \
    ./configure --enable-static --disable-cli --enable-pic --bit-depth=8 --chroma-format=420 && make -j3 && make install
RUN curl -fsSL --retry 4 --retry-all-errors --max-time 200 https://ffmpeg.org/releases/ffmpeg-8.1.4.tar.xz -o /licenses/ffmpeg.tar.xz && \
    echo '8155bdaf6640bfcec206d543a152832d1737a225eb64edf7d9e4f912f0f04bac  /licenses/ffmpeg.tar.xz' | sha256sum -c - && \
    mkdir ff && tar xJf /licenses/ffmpeg.tar.xz -C ff --strip-components=1 && cd ff && cp COPYING* LICENSE.md /licenses/ && \
    ./configure --disable-everything --disable-autodetect --disable-network --disable-doc --disable-debug --disable-ffplay \
    --enable-small --enable-static --extra-ldflags=-static --pkg-config-flags=--static --enable-gpl --enable-libx264 \
    --enable-protocol=file,pipe --enable-demuxer=mov --enable-muxer=mp4,null --enable-decoder=h264,aac \
    --enable-encoder=libx264,wrapped_avframe --enable-parser=h264,aac --enable-filter=scale,format,setsar,transpose,hflip,vflip,trim,atrim && \
    make -j3 ffmpeg ffprobe && cp ffmpeg ffprobe / && /ffmpeg -version && /ffprobe -version

FROM golang:1.26-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download && go mod verify
COPY *.go ./
RUN CGO_ENABLED=0 go test ./... && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /meta-resources .
FROM scratch
COPY --from=media /ffmpeg /ffprobe /
COPY --from=media /licenses /licenses
COPY --from=build /etc/ssl/certs/ca-certificates.crt /etc/ssl/certs/ca-certificates.crt
COPY --from=build /meta-resources /meta-resources
USER 65532:65532
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 CMD ["/meta-resources", "health"]
ENTRYPOINT ["/meta-resources"]
