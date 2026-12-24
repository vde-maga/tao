# tao

Escreva uma lista das suas openings de anime favoritas e receba um vídeo com todas, já com a posição, o nome da música, o anime e quem canta.

*[English below](#english)*

## Abrir o programa

1. Nesta página, clique em **Code** e depois em **Download ZIP**.
2. Extraia o ficheiro: clique nele com o botão direito e escolha **Extrair tudo**.
3. Na pasta nova, abra o ficheiro do seu computador:
   - Windows: **Iniciar no Windows**
   - Mac: **Iniciar no Mac** (na primeira vez, clique com o botão direito e escolha **Abrir**)
   - Linux: **Iniciar no Linux**

A primeira vez demora uns minutos, porque o programa vai buscar o que precisa. Depois abre-se uma página no navegador. Deixe a janela preta aberta enquanto usa o programa; para sair, feche-a.

Se o Windows mostrar um aviso azul, clique em **Mais informações** e em **Executar mesmo assim**.

## Fazer um vídeo

1. **Escreva a lista**, uma opening por linha. Pode ser a música, o anime, ou os dois:

   ```text
   Gurenge - Demon Slayer
   Blue Bird
   Naruto Shippuden opening 16
   ```

2. **Veja se são estas.** As linhas a amarelo precisam da sua ajuda: confirme, troque por outra ou tire. Pode ver cada opening e escolher o momento em que começa.
3. **Faça o vídeo.** Quando estiver pronto, pode vê-lo ali mesmo. Fica guardado na pasta `tao`, dentro dos seus Vídeos.

Falta uma opening? Em **Trocar**, escolha **Usar um vídeo do meu computador**.

### Mudar o aspeto

Não precisa de mexer em nada: o aspeto normal já vem pronto. Se quiser mudar, antes de fazer o vídeo carregue em **Personalizar o aspeto**.

- Escolha um dos aspetos prontos, ou mude cada parte no seu separador: **Início**, **Cartão**, **Legenda**, **Saída** e **1.º lugar**.
- A imagem grande mostra como vai ficar. Pode arrastar a legenda para outro sítio e carregar em **Ver em movimento**.
- Na linha do tempo, por baixo da imagem, dois cliques juntam um ponto a um movimento. Em cada ponto escolhe o sítio, o tamanho, a rotação e a visibilidade.
- **Anular** desfaz a última mudança e **Voltar ao aspeto normal** desfaz todas. Pode guardar os seus aspetos com um nome ou num ficheiro.

O vídeo é para uso pessoal. As músicas e as imagens têm dono, e as [regras do AnimeThemes](https://animethemes.moe/about/terms-of-service) proíbem ganhar dinheiro com elas. Leia também o [aviso legal](DISCLAIMER.md).

---

## English

tao turns a list of anime openings into one video, with the position, song, anime and artist on screen. Download the ZIP, extract it and open the **Iniciar** file for your system. The page has an English button.

**Customise the look**, before making the video, changes what is written, its lettering, colours and place, the card between openings, the title at the start and every movement, with keyframes on a timeline. The preview is rendered exactly like the video. Nothing has to be changed to make a video.

### Command line

With [uv](https://docs.astral.sh/uv/) installed:

```bash
uv run tao                                  # open the app
uv run tao make list.txt -o top.mp4 --accept-animethemes-terms
uv run tao make list.txt --full --countdown --height 720
```

The terms only have to be accepted once. ffmpeg is included; set `IMAGEIO_FFMPEG_EXE` to use another one.

`make` stops when a match is uncertain. Either accept the best guesses with `--best-guess`, or choose by hand:

```bash
uv run tao resolve list.txt                 # writes list.lock.json
uv run tao make list.lock.json -o top.mp4
```

In that file, copy one of the `alternatives` over `opening`, or set `start` to the second at which the excerpt begins.

To use a look saved to a file from the app:

```bash
uv run tao make list.txt -o top.mp4 --style tao-look.json
```

`--transition` is `number` (default), `fade`, `crossfade` or `none`. `--skip-missing` leaves out openings that were not found.

### List format

- `Song - Anime` or `Anime - Song`, or just one of them
- `Anime OP3` picks an opening by its number
- `# Title` on its own line names the video
- Numbering is optional

A `.json` list can also use local videos and set the output:

```json
{
  "title": "My top 2",
  "output": { "width": 1280, "height": 720, "excerpt_seconds": 30 },
  "entries": [
    { "rank": 1, "title": "Gurenge", "anime": "Demon Slayer" },
    { "rank": 2, "title": "My own edit", "source": "videos/edit.mp4" }
  ]
}
```

### Where the data comes from

- [AnimeThemes](https://animethemes.moe) provides the videos and their details.
- [MusicBrainz](https://musicbrainz.org) provides other titles of a song, such as its English or Japanese name, when AnimeThemes does not recognise it.

### Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format . && uv run mypy
```

`nix develop` opens a shell with everything needed. Pushing a tag such as `v1.0.0` publishes a standalone program for Windows, Mac and Linux.

The code is under the [MIT license](LICENSE). The fonts Dela Gothic One and M PLUS 1p are under the SIL Open Font License.
