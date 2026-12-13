#!/bin/sh
# Optional Linux builder. Requires cmake, g++, make, ca-certificates and curl.
# The two MIT notices travel with the executable and the model.
set -eu
target="${1:-/opt/dance-whisper}"
mkdir -p "$target"
target=$(cd "$target" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

fetch() {
    curl -fsSL --proto '=https' --retry 3 --max-time 240 "$1" -o "$2"
    printf '%s  %s\n' "$3" "$2" | sha256sum -c -
}

# whisper.cpp v1.9.6, OpenAI's license and the multilingual tiny GGML model.
fetch https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/96ec4d9823e9d0211944172da35f9f29134af990 \
    source.tar.gz 4d46e659151f31535b3947e322a58b0c604d3cbe93dfb284294e989a19d25ad7
tar -xzf source.tar.gz --strip-components=1
fetch https://raw.githubusercontent.com/openai/whisper/86098128c0b4f24f0e2aa2994de830614b474227/LICENSE \
    openai-LICENSE b5d65a59060e68c4ff940e1eddfa6f94b2d68fdf58ed7f4dd57721c997e35e9d
fetch https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-tiny.bin \
    ggml-tiny.bin be07e048e1e599ad46341c8d2a135645097a538221678b7acdd1b1919c6e1b21

# Avoid build-host-specific CPU instructions, runtime downloads and GPU libraries.
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
    -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_AVX=OFF -DGGML_AVX2=OFF \
    -DGGML_BMI2=OFF -DGGML_SSE42=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF -DWHISPER_CURL=OFF \
    -DWHISPER_BUILD_TESTS=OFF -DWHISPER_BUILD_SERVER=OFF
cmake --build build --target whisper-cli --parallel 2
install -m 755 build/bin/whisper-cli "$target/"
install -m 644 ggml-tiny.bin openai-LICENSE "$target/"
install -m 644 LICENSE "$target/whisper.cpp-LICENSE"
# Validate the CLI, model and JSON format on the upstream sample before
# publishing the build layer. Only public test audio is used.
"$target/whisper-cli" -m "$target/ggml-tiny.bin" -f samples/jfk.wav -l en \
    -ng -t 2 -ml 44 -sow -sns -oj -of smoke >/dev/null
grep -qi 'country' smoke.json
grep -q '"offsets"' smoke.json
