# 서드파티 고지

이 프로그램은 아래 오픈소스를 고치지 않고 그대로 씁니다. 저장소에는 이 꾸러미들의 소스나 실행 파일을 넣지 않았습니다.
`pip install -r requirements.txt` 로 설치하면 각 꾸러미의 라이선스 전문이 설치된 꾸러미의 `*.dist-info` 폴더 안에 함께 들어옵니다.

| 꾸러미 | 판 | 라이선스 | 쓰는 곳 |
|---|---|---|---|
| [pypdf](https://github.com/py-pdf/pypdf) | 6.21.2 | BSD-3-Clause | PDF 합치기·빼내기, 북마크 읽고 쓰기 |
| [pypdfium2](https://github.com/pypdfium2-team/pypdfium2) (`pypdfium2_raw`, `pypdfium2_cfg` 포함) | 5.14.0 | Apache-2.0 또는 BSD-3-Clause | 쪽 미리보기 그림 |

## PDFium 과 그 부속 라이브러리

pypdfium2 배포본 안에는 PDFium(BSD-3-Clause)과 PDFium 이 쓰는 부속 라이브러리(FreeType, libjpeg-turbo, libpng, zlib, OpenJPEG, Little CMS, ICU 등)가 들어 있습니다.
이들의 고지 전문은 pypdfium2 배포본에 함께 들어 있습니다(설치된 `pypdfium2-<판>.dist-info` 의 `licenses` 폴더).

## 쓰지 않는 것

- PyMuPDF(AGPL-3.0), pikepdf 는 쓰지 않습니다.
- 인터넷이나 AI 로 파일을 보내는 기능은 없습니다.
