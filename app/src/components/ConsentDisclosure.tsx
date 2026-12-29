/** Shown whenever external summary is (being) turned on — SPEC 9.1. */
export function ExternalSummaryDisclosure() {
  return (
    <div className="disclosure" role="note" aria-label="외부 요약 안내">
      <p className="disclosure__title">외부 요약을 켜면</p>
      <dl className="disclosure__list">
        <div>
          <dt>목적</dt>
          <dd>녹음한 강의 전체의 전사에서 근거가 연결된 노트를 만듭니다. 세션을 종료할 때 한 번 요청합니다.</dd>
        </div>
        <div>
          <dt>받는 곳</dt>
          <dd>OpenAI (Responses API, 서버 저장 끔 요청 · 도구·첨부·검색 없음)</dd>
        </div>
        <div>
          <dt>보내는 범위</dt>
          <dd>이 세션 전체의 전사 텍스트와 구간 ID만 보냅니다. 원음·영상·강의명, 그리고 어디서 졸았는지는 보내지 않습니다.</dd>
        </div>
        <div>
          <dt>비용</dt>
          <dd>ReFocus와 별도로 본인 OpenAI 키에 과금됩니다. 월 한도를 넘는 요청은 보내기 전에 차단합니다.</dd>
        </div>
        <div>
          <dt>회수</dt>
          <dd>이미 보낸 데이터의 회수나 외부 서비스에서의 삭제는 보장할 수 없습니다.</dd>
        </div>
      </dl>
    </div>
  );
}
