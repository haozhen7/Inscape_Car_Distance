# Inscape 법인차량 운영 에이전트

요구사항 자료의 세션 2를 기준으로 구성했다. 운전 직원은 출발·도착 계기판 사진으로 운행일지를 남기고 법인차량을 예약한다. P&C팀은 관리 권한 범위에서 판독 오류를 검토하고 확정 기록을 출력한다.

| 파일 | 사용처 |
| --- | --- |
| [instructions.md](instructions.md) | 직원·P&C팀 요청과 도구 호출을 처리하는 시스템 지침 |
| [tools.json](tools.json) | 예약, 계기판 판독, 일지 등록·조회 도구의 입력 스키마 |
| [odometer_prompt.md](odometer_prompt.md) | 이미지 모델에 전달할 누적거리 판독 지침 |
| [odometer.py](odometer.py) | 이미지 모델 호출, 판독 결과 검증, 두 사진의 이동거리 계산 |
| [workbook.py](workbook.py) | 확정된 운행 데이터를 Inscape 원본 엑셀 양식에 입력하는 모듈 |
| [evaluate_odometer.py](evaluate_odometer.py) | 교체 가능한 사진·정답 목록으로 누적거리 판독과 운행 결과 평가 |

## 사진에서 운행기록까지

1. 앱이 출발 사진을 로그인 세션의 현재 운행에 등록한다. 운행 식별자(`trip_context_id`), 사진 식별자(`photo_id`), 단계(`start` 또는 `end`), 차량 또는 예약, 실제 촬영 흐름에서 앱이 기록한 운행 시각을 서비스가 관리한다. 사진을 나중에 올린 경우 실제 시각은 직원이 확인한다.
2. `read_odometer_photo` 핸들러가 현재 요청자와 운행에 속한 사진을 읽어 `TripPhoto`를 만든다. `read_odometer(photo, vision_model)`은 이미지 바이트, 미디어 유형, 판독 지침, 출력 스키마를 이미지 모델 어댑터에 전달한다. 어댑터는 모델 응답을 디코딩한 JSON 객체를 반환한다. 성공한 판독값을 사진 및 운행에 연결해 보관하고 `reading_id`를 발급한다.
3. 도착 사진도 같은 흐름으로 판독한다. 판독 보류 사유도 사진 단계와 함께 보관한다. 재촬영 시 현재 운행에서 해당 단계의 최신 사진과 판독을 사용한다.
4. 두 판독 ID가 준비되면 `record_trip` 핸들러가 현재 운행에 해당하는 최신 판독인지 검증하고 `calculate_distance_km(start, end)`를 호출한다. 이 함수는 단계, 운행 식별자, 사진 중복, 단위 일치, 누적값 순서를 확인한다. 예를 들어 12,450km와 12,520km의 차이는 70km다. 두 사진 모두 mi이면 차이를 km로 변환한다.
5. 핸들러가 출발·도착 시각과 차량을 확인한 뒤 계산 결과를 저장한다. 출발지·도착지·목적은 제공된 경우에 포함한다. 판독이 보류되거나 누적값이 역전되면 검토 절차로 이어진다.

앱은 모델에 업무 시간대, 현재 시각, 조회 권한과 현재 운행의 문맥을 전달한다. 운행 문맥에는 `trip_context_id`, 차량 또는 예약 식별자, 각 단계의 최신 사진 ID와 확인된 판독 ID, 실제 시각, 촬영 흐름에서 등록 의사를 확인했는지 여부를 포함한다. 도착 단계에도 같은 운행의 출발 판독 ID를 전달한다.

서비스는 로그인 세션으로 요청자와 P&C 조회 권한을 확인한다. 예약 확정 시점에 시간 중복을 방지하고, 쓰기 요청을 재시도할 때 같은 요청 ID를 사용한다. 업무 시간대 초기값은 `Asia/Seoul`이며 시각은 UTC 오프셋을 포함한 RFC 3339 형식으로 전달한다.

## P&C 검토 및 회사 지정 양식 출력

1. `request_odometer_review`는 현재 운행의 최신 사진과 판독 결과에서 오류 사유를 가져온다. 같은 운행에 처리 대기 중인 건이 있으면 기존 번호를 재사용한다. 아직 도착하지 않은 운행도 사진 판독 오류를 접수할 수 있다.
2. P&C팀은 `list_odometer_reviews`에서 출발·도착 사진, 판독 결과, 사유를 확인한다. 사진이나 판독 결과가 갱신되면 검토 버전도 갱신한다.
3. `resolve_odometer_review`는 최신 검토 버전과 P&C 권한을 확인한 뒤, 관리자가 확인한 누적값과 단위를 `Decimal`로 읽고 `calculate_odometer_delta_km`을 호출한다. 두 사진, 차량과 실제 시각을 확인한 뒤 검토 완료와 일지 등록을 한 번에 처리한다. 원래 판독 결과, 수정값, 처리자와 시각을 남긴다. 재촬영 후 정상 판독으로 먼저 등록되면 대기 중인 검토를 `superseded`로 종료한다. 한 운행에 대한 재시도나 동시 처리는 기존 일지로 수렴해야 한다.
4. `export_trip_log_workbook`은 현재 세션에 출력 권한이 있는 확정 운행을 읽는다. 서비스는 차량 유형을 등록 정보에서 확인하고, 법인은 차량별, 개인용은 운전자·정산월별로 묶어 `write_workbook`에 전달한다. 법인차량 XLSX와 개인차량 XLSX의 빈 원본을 각각 사용하고, 생성한 파일을 운영 서비스에 보관해 다운로드 링크를 반환한다.

## Inscape 양식 입력

| 양식 | 입력 칸 | 데이터 출처 |
| --- | --- | --- |
| 법인 | 제목 A1 | 등록 차량번호와 차명 |
| 법인 | A~D 출발·도착 날짜와 시간 | 앱이 기록한 실제 운행 시각 |
| 법인 | E~F 부서와 성명 | 앱 로그인 사용자 또는 확정 운행의 사원 정보 |
| 법인 | G~I 주행 전·후 누적거리와 주행거리 | 출발·도착 ODO와 검증한 차이 |
| 법인 | J 목적지, K 주유, L 카드사용 | 확정 목적지, 주유·결제 기록 |
| 개인 | A4/B4 부서·작성자, A열 날짜 | 개인차량 사용자와 실제 출발 날짜 |
| 개인 | C~H 계정·외근/출장·업체·경로, Q~R 프로젝트·적요 | 확인된 예약 또는 정산 정보 |
| 개인 | I 소요거리, K~O 추가 비용 | 두 ODO의 차이와 확인된 비용 |
| 개인 | B 요일, J 유류환산, P 합계, I7:P7 총합 | 원본의 수식 유지. 유류환산은 R6 기준값 적용 |

출발·도착 계기판 사진은 두 누적값의 출처다. 차량·운전자·일시는 앱에서 연결하며, 목적지·주유·카드·프로젝트·비용이 확인되지 않으면 해당 칸은 원본의 빈 상태를 유지한다. 법인차량 제목은 내보내는 등록 차량의 정보로 채운다. 개인차량 R6은 `fuel_rate_krw_per_km`으로 해당 정산월의 기준값을 지정할 수 있다. 생략하면 입력한 원본의 R6을 사용한다. 제공된 엑셀 원본은 190, PDF 작성 예시는 180이므로 출력 서비스가 정산월에 맞는 값을 전달한다.

서비스에서 `write_workbook(template, output, form, header, trips)`을 호출한다. 기록 입력에는 `actual_start_at`, `actual_end_at`, `odometer_start`, `odometer_end`, `odometer_unit`이 필요하다. 법인 `header`에는 `vehicle_plate`와 `vehicle_name`을 전달한다. 개인 `header`에는 `department`, `driver_name`, 필요 시 정산 기준값을 전달한다. 양식의 준비된 행은 법인 27행과 개인 71행이다. 건수가 이를 넘으면 출력 서비스에서 파일을 나눠 전달한다.

```sh
python3 -B -m agent.workbook corporate path/to/template.xlsx path/to/records.json path/to/output.xlsx
python3 -B -m agent.workbook personal path/to/template.xlsx path/to/records.json path/to/output.xlsx
```

입력 JSON은 `{"header": {...}, "trips": [...]}` 형태다. 개인 비용 키는 `toll_krw`, `parking_krw`, `per_diem_krw`, `holiday_work_krw`, `other_krw`다. 법인 주유 키는 `fuel_liters`, `fuel_amount_krw`, `card_type`이다. 출발·도착 시각에는 UTC 오프셋을 포함한다.

## 도구 응답

성공은 `{"ok":true,"data":{...}}`, 업무 오류는 `{"ok":false,"error":{"code":"...","message":"..."}}` 형식을 사용한다. 조회 결과가 없으면 빈 목록을 반환한다.

| 도구 | 성공 응답의 `data` |
| --- | --- |
| `find_vehicles`, `list_available_vehicles` | `vehicles` 배열. 각 차량은 `vehicle_id`, `label`을 포함한다. |
| `list_my_reservations` | `reservations` 배열 |
| `create_reservation`, `cancel_reservation` | 변경된 `reservation` 객체 |
| `read_odometer_photo` | `reading` 객체. 판독 상태와 사진의 출발·도착 단계를 반환한다. |
| `record_trip` | 저장된 `trip_log` 객체 |
| `request_odometer_review` | 접수된 `review` 객체 |
| `list_odometer_reviews` | `reviews` 배열 |
| `resolve_odometer_review` | 완료된 `review`와 저장된 `trip_log` 객체 |
| `list_my_trip_logs`, `list_managed_trip_logs` | `trip_logs` 배열. 관리 조회에는 권한 범위의 운전자 표시명을 포함한다. |
| `export_trip_log_workbook` | `file_name`, `download_url`, `record_count` |

- `reservation`은 `reservation_id`, `vehicle`, `start_at`, `end_at`, `status`와 저장된 경우 `purpose`를 반환한다. 상태값은 `booked`, `cancelled`, `completed`다.
- `reading`에는 `photo_id`, `stage`, `trip_context_id`, `status`를 포함한다. `status: "readable"`에는 `reading_id`, `value`(십진 문자열), `unit`을 반환한다. `status: "review_required"`에는 [판독 지침의 사유](odometer_prompt.md)를 `reason`으로 반환한다. 어댑터 오류나 `invalid_model_output`은 `TEMPORARY_FAILURE`로 처리한다.
- `review`에는 `review_id`, `review_revision`, `trip_context_id`, `status`(`pending`, `resolved`, `superseded`), `reason`, 단계별 사진 참조와 판독 결과를 포함한다. 제공된 사진·판독만 반환하며 사진은 앱이 현재 세션 권한으로 연다.
- `trip_log`는 `trip_log_id`, `vehicle`, `actual_start_at`, `actual_end_at`, `source`(`photo`, `manual`, `reviewed_photo`), `odometer_start`, `odometer_end`, `odometer_unit`, `distance_km`를 반환한다. 거리 값은 십진 문자열이다. `origin`, `destination`, `purpose`, `reservation_id`는 기록에 있는 경우에 반환한다.
- 처리할 오류로 `CONFLICT`(예약 중복), `UNAVAILABLE`(차량 이용 불가), `NOT_FOUND`(대상 확인 불가), `NOT_ALLOWED`(권한·정책), `INVALID_INPUT`(입력값 확인 필요), `ACTUAL_TIMES_REQUIRED`(누락된 실제 시각), `ODOMETER_PAIR_INVALID`(두 판독값 확인 필요), `REVIEW_UPDATED`(검토 버전 변경), `ALREADY_RECORDED`(이미 등록된 운행), `TEMPORARY_FAILURE`(일시 장애)가 있다. 시각이 누락되면 `error.fields` 배열에 누락된 `actual_start_at` 또는 `actual_end_at`을 반환한다. 판독 쌍이 유효하지 않으면 `OdometerPairError`의 사유를 `error.reason`으로 반환한다.

## 검증

저장소 루트에서 `python3 -B -m unittest discover -s agent`를 실행하면 모의 이미지 모델로 판독 결과 처리, 거리 계산, 평가 집계를 검증한다.

공식 평가 데이터는 출발·도착 사진과 정답을 아래 형식의 JSON 목록으로 연결한다. 사진 경로는 JSON 파일 기준이다. 실제 평가에는 운행 사진 쌍 15세트 이상을 넣고 정상·흐림·TRIP 표시·누적값 역전 사례를 함께 확인한다.

```json
[
  {
    "case_id": "trip-001",
    "start": {"path": "photos/001-start.jpg", "expected": {"value": "12450", "unit": "km"}},
    "end": {"path": "photos/001-end.jpg", "expected": {"value": "12520", "unit": "km"}},
    "expected_trip": {"distance_km": "70"}
  }
]
```

흐릿한 사진의 사진 정답은 `{"issue":"unreadable_odometer"}`, TRIP만 보이는 사례는 `{"issue":"odometer_not_found"}`를 사용한다. 두 경우의 운행 정답은 `{"issue":"review_required"}`다. 누적값 역전의 운행 정답은 `{"issue":"odometer_decreased"}`다.

```sh
python3 -B -m agent.evaluate_odometer path/to/cases.json --vision-adapter your_module:analyze
```

어댑터는 위 사진 판독 흐름에서 정의한 이미지 바이트, 미디어 유형, 지침, 출력 스키마를 순서대로 받는다. 평가 결과는 사진별 ODO와 단위 정확도, 운행 결과 일치 건수, 두 사진과 운행 결과가 모두 일치한 건수를 별도로 출력한다.

| 연결 후 확인할 상황 | 기대 동작 |
| --- | --- |
| 출발 사진만 촬영 | 출발 값을 보관하고 도착 사진을 기다린다. |
| 같은 운행의 두 사진에 12,450km와 12,520km가 표시됨 | 70km 운행일지를 등록한다. |
| 도착 사진이 흐리거나 Trip A 값만 표시됨 | P&C 검토를 접수하고 도착 ODO가 보이는 사진을 요청한다. |
| 도착 값이 출발 값보다 작음 | P&C 검토를 접수하고 자동 등록을 보류한다. |
| P&C 관리자가 오류 건의 최신 사진과 누적값을 확인 | 수정된 누적거리로 재계산해 확정 기록을 등록한다. |
| P&C팀에서 이번 달 운행기록을 요청 | 세션의 관리 권한 범위에 있는 기록만 조회한다. |
| “내일 오후 2시부터 4시까지 아무 차량이나 예약해줘.” | 가능 차량을 조회해 예약하고 성공 응답의 차량·예약번호를 안내한다. |
| 같은 차량의 예약 시간이 전체 또는 일부 겹침 | 운영 서비스의 중복 응답을 받아 예약이 확정되지 않았음을 안내한다. |
| 예약을 취소한 뒤 같은 차량과 기간으로 새로 예약 | 가능 여부를 다시 조회하고 운영 서비스가 확정하면 새 예약번호를 안내한다. |

### macOS 로컬 판독과 사진 쌍 검증

macOS에서 `swiftc agent/recognize.swift -o agent/recognize`로 Vision 판독기를 빌드한다. 기존 판독 함수의 어댑터로 `agent.local_ocr:analyze`를 사용한다. 이 어댑터는 km 계기판용이다. `python3 -B -m agent.local_ocr 사진경로들`은 파일명 첫 마침표 앞의 식별자를 dashboard_labels.json과 연결하고 km_model.json을 다시 학습한다. 정답은 사진을 직접 읽은 임시 기준값이며 null은 판독 보류다. 중복 파일을 한 번만 사용하고 한 장씩 제외한 교차검증 결과와 전체 학습 후 예측을 출력한다. 숫자 판독은 Apple Vision이 수행하고 로지스틱 회귀가 거리 후보를 분류한다. 명시적 Total/ODO 표기는 우선한다.

Pillow가 설치된 환경에서 `agent.photo_trip.preview_trip(start_path, end_path, analyze)`로 지정된 두 사진의 EXIF 원본 촬영 시각과 UTC 오프셋을 읽어 양식 입력용 dict를 만든다. 촬영 시각은 검증용이며 실제 기록은 차량, 운행 짝과 실제 시각이 확인된 경우에만 확정한다.

### 사진 판독 HTTP API

아래 CNN 판독 설치 절차를 마친 뒤 저장소 루트에서 서버를 실행한다.

```sh
.venv-cnn/bin/python -m agent.odometer_api --host 127.0.0.1 --port 8000
```

`POST /ai/odometer`는 `multipart/form-data`의 `photo` 필드로 JPEG 또는 PNG 한 장을 받는다. 요청 본문 한도는 16 MiB다.

```sh
curl --form 'photo=@dashboard.jpg;type=image/jpeg' http://127.0.0.1:8000/ai/odometer
```

판독 성공은 HTTP 200과 숫자형 누적거리(km)를 반환한다.

```json
{"success": true, "odometer_km": 25086, "message": null}
```

누적거리를 확정하기 어려운 사진에는 HTTP 200과 재촬영 문구를 반환한다. 앱에서는 `success`로 판독 성공 여부를 확인하고, 실패한 사진의 `message`를 사용자에게 표시한다.

```json
{"success": false, "odometer_km": null, "message": "누적 주행거리(ODO)를 확인하기 어렵습니다. 빛 반사를 피해 ODO 숫자와 km 단위가 선명하게 보이도록 다시 촬영해 주세요."}
```

잘못된 업로드는 요청 오류 상태와 원인을 반환한다. 로컬 판독기를 실행할 수 없거나 실행에 실패하면 HTTP 503과 `message: "ocr_unavailable"`을 반환한다.

### 운행 사진을 회사 양식에 연결

차량 관리 앱의 서버에서는 출발·도착 사진을 받을 때마다 `agent.trip_export.upload_odometer(photo_bytes, media_type, odometer_url=...)`를 호출한다. 앱이 같은 운행의 단계별로 반환된 `Decimal` 값을 보관하고, 두 값이 준비되면 `export_trip_from_readings(template, output, form, header, trip, start_km=..., end_km=...)`를 호출한다. `trip`에는 앱에서 확인한 `actual_start_at`, `actual_end_at`과 확인된 운행 정보를 전달한다. `form`은 법인 `corporate` 또는 개인 `personal`이다. 누적값이 역전되거나 판독이 실패하면 기존 오류 사유를 앱에 전달해 재촬영 또는 확인에 사용한다.

두 사진을 한 번에 처리할 때는 서버를 실행한 상태에서 아래 명령을 사용한다. 사진별로 HTTP 요청을 한 번씩 보내고 결과를 원본 양식의 새 복사본으로 출력한다.

```sh
python3 -B -m agent.trip_export corporate template.xlsx trip.json start.jpg end.jpg result.xlsx
```

`trip.json`에는 차량과 운행 정보를 담는다.

```json
{
  "header": {"vehicle_plate": "12가3456", "vehicle_name": "업무 차량"},
  "trip": {
    "actual_start_at": "2026-12-19T09:00:00+09:00",
    "actual_end_at": "2026-12-19T10:00:00+09:00"
  }
}
```

판독기를 별도 호스트에서 실행하면 `--odometer-url`에 `/ai/odometer`까지 포함한 URL을 지정한다.

### 사전학습 CNN으로 텍스트 영역 판독

[OpenCV Zoo의 PP-OCRv3 영어 텍스트 탐지 모델](https://github.com/opencv/opencv_zoo/blob/main/models/text_detection_ppocr/README.md)이 계기판의 텍스트 후보 영역을 찾는다. Apple Vision이 잘라낸 영역을 읽고 기존 누적거리 분류기가 ODO 값을 선택한다. EXIF 방향을 적용하고, 잘라낸 영역의 좌표를 원본 사진에 맞춰 분류기에 전달한다.

저장소 루트에서 Python 3.10–3.12 가상환경에 의존성을 설치하고 macOS 판독기를 빌드한다.

```sh
python3 -m venv .venv-cnn
.venv-cnn/bin/python -m pip install -r agent/requirements-cnn.txt
mkdir -p agent/models
curl --fail --location --output agent/models/text_detection_en_ppocrv3_2023may.onnx \
  https://huggingface.co/opencv/text_detection_ppocr/resolve/eb8f1ab/text_detection_en_ppocrv3_2023may.onnx
swiftc agent/recognize.swift -o agent/recognize
```

API 서버는 CNN으로 검출한 영역을 Apple Vision에 전달한다. 기본 모델 파일은 `agent/models/text_detection_en_ppocrv3_2023may.onnx`이고, 같은 모델을 다른 경로에서 읽을 때 `--cnn-model`을 지정한다.

```sh
.venv-cnn/bin/python -m agent.compare_odometer \
  --cnn-model agent/models/text_detection_en_ppocrv3_2023may.onnx \
  --output outputs/cnn-validation/accuracy.json \
  ~/Downloads/*-1.\ *계기판*
```

비교는 파일 내용이 같은 중복 사진을 1장으로 집계한다. 각 사진을 학습에서 뺀 분류기 가중치를 두 방식에 동일하게 사용하며, 정답이 있는 사진을 기준으로 수치 완전 일치율을 계산한다. CNN 경로의 수치는 잘라낸 영역으로만 판독한 결과다.
