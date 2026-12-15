"""Explicit system-text catalogs. User names, biographies and messages never enter this layer."""
import re

LANGUAGES = {'zh_CN': '简体中文', 'en': 'English', 'ja': '日本語', 'ko': '한국어', 'ru': 'Русский'}

# Chinese source | English | Japanese | Korean | Russian
ROWS = '''
数字账号|Account number|アカウント番号|계정 번호|Номер аккаунта
请使用数字账号和密码登录|Sign in with your account number and password|アカウント番号とパスワードでログインしてください|계정 번호와 비밀번호로 로그인하세요|Войдите по номеру аккаунта и паролю
账号或密码错误，请使用数字账号登录|Incorrect account or password. Use your account number.|アカウント番号またはパスワードが違います|계정 번호 또는 비밀번호가 올바르지 않습니다|Неверный номер аккаунта или пароль
请输入对方的数字账号|Enter their account number|相手のアカウント番号を入力|상대의 계정 번호 입력|Введите номер аккаунта получателя
发起群聊 / 发起私聊 / 添加好友|New group / Private chat / Add friend|グループ作成 / 個別チャット / 友だち追加|그룹 만들기 / 개인 채팅 / 친구 추가|Новая группа / Личный чат / Добавить друга
邀请成员|Invite members|メンバーを招待|멤버 초대|Пригласить участников
选择好友或填写数字账号|Select a friend or enter an account number|友だちを選ぶかアカウント番号を入力|친구 선택 또는 계정 번호 입력|Выберите друга или введите номер аккаунта
对方同意邀请后加入群聊|They join after accepting the invitation|相手が招待を承認すると参加します|상대가 초대를 수락하면 참여합니다|Пользователь присоединится после принятия приглашения
发送邀请|Send invitation|招待を送信|초대 보내기|Отправить приглашение
群邀请|Group invitation|グループ招待|그룹 초대|Приглашение в группу
群邀请已发送|Group invitation sent|グループ招待を送信しました|그룹 초대를 보냈습니다|Приглашение в группу отправлено
群邀请已处理|Group invitation processed|グループ招待を処理しました|그룹 초대를 처리했습니다|Приглашение обработано
邀请 {name} 加入 {group}|Invited {name} to {group}|{name} を {group} に招待|{name}님을 {group}에 초대함|Приглашение {name} в {group}
{name} 邀请你加入 {group}|{name} invited you to {group}|{name} から {group} への招待|{name}님이 {group}에 초대했습니다|{name} приглашает вас в {group}
请先打开群聊并连接服务器|Open a group chat and connect first|先にグループを開いて接続してください|먼저 그룹 채팅을 열고 연결하세요|Сначала откройте группу и подключитесь
请求超时，请刷新通知确认结果|Request timed out. Refresh notifications to confirm the result.|タイムアウトしました。通知を更新して確認してください|요청 시간 초과. 알림을 새로고침하여 확인하세요|Время ожидания истекло. Обновите уведомления
发起群聊|Start a group chat|グループチャットを作成|그룹 채팅 시작|Создать групповой чат
创建群聊|Create group chat|グループを作成|그룹 채팅 만들기|Создать группу
群名称（2～40 个字符）|Group name (2–40 characters)|グループ名（2～40文字）|그룹 이름 (2~40자)|Название группы (2–40 символов)
群名称长度应为 2～40 个字符|Group name must contain 2–40 characters|グループ名は2～40文字です|그룹 이름은 2~40자여야 합니다|Название должно содержать 2–40 символов
正在创建群聊…|Creating group chat…|グループを作成中…|그룹 채팅 생성 중…|Создание группы…
群聊已创建|Group chat created|グループを作成しました|그룹 채팅을 만들었습니다|Группа создана
创建群聊失败|Group creation failed|グループ作成に失敗|그룹 생성 실패|Не удалось создать группу
创建群聊超时，请同步群聊列表确认结果|Creation timed out. Sync the group list to check the result.|作成がタイムアウトしました。一覧を同期して確認してください|생성 시간이 초과되었습니다. 목록을 동기화하여 확인하세요|Время ожидания истекло. Синхронизируйте список групп для проверки
搜索群成员/账号|Search members / account|メンバー名・番号を検索|멤버 / 계정 검색|Поиск участника / аккаунта
匹配 {count} 位成员|{count} matching members|一致するメンバー：{count}人|일치하는 멤버 {count}명|Найдено участников: {count}
未找到匹配的成员|No matching members|一致するメンバーはいません|일치하는 멤버가 없습니다|Участники не найдены
正在加载成员列表…|Loading member list…|メンバー一覧を読み込み中…|멤버 목록 불러오는 중…|Загрузка списка участников…
匿名发送不使用字体样式|Anonymous messages use plain text|匿名メッセージは標準書式です|익명 메시지는 기본 글꼴을 사용합니다|Анонимные сообщения без оформления
不能向自己或 Agent 申请好友|You cannot send friend requests to yourself or Agent|自分やAgentには友だち申請できません|자신이나 Agent에게 친구 요청을 보낼 수 없습니다|Нельзя отправить заявку себе или Agent
对方已发来好友申请，请到通知中处理|They already sent you a request. Open Notifications to respond.|相手からの申請があります。通知で対応してください|상대방의 요청이 있습니다. 알림에서 처리하세요|Вам уже отправлена заявка. Ответьте в уведомлениях
只有申请接收人可以处理好友申请|Only the recipient can respond to a friend request|申請の受信者のみ対応できます|요청을 받은 사람만 처리할 수 있습니다|Только получатель может ответить на заявку
此申请已经处理|This request has already been processed|この申請は処理済みです|이미 처리된 요청입니다|Эта заявка уже обработана
好友申请参数无效|Invalid friend request parameters|友だち申請のパラメータが無効です|친구 요청 매개변수가 올바르지 않습니다|Неверные параметры заявки
用户不存在|User not found|ユーザーが見つかりません|사용자를 찾을 수 없습니다|Пользователь не найден
列表起始位置无效|Invalid list offset|リストの開始位置が無効です|목록 시작 위치가 올바르지 않습니다|Неверное смещение списка
聊天对象|Chat partners|会話相手|대화 상대|Собеседники
通知|Notifications|通知|알림|Уведомления
添加好友|Add friend|友だちを追加|친구 추가|Добавить друга
好友申请|Friend request|友だち申請|친구 요청|Заявка в друзья
群通知|Group notification|グループ通知|그룹 알림|Уведомление группы
好友申请与群通知|Friend requests and group notices|友だち申請とグループ通知|친구 요청 및 그룹 알림|Заявки в друзья и уведомления групп
请输入对方的账号或原用户名|Enter their account number or original username|相手のアカウント番号または元のユーザー名|상대의 계정 번호 또는 기존 사용자 이름 입력|Введите номер аккаунта или исходное имя пользователя
申请说明（最多 200 字，可留空）|Request message (up to 200 characters, optional)|申請メッセージ（200文字以内、省略可）|요청 메시지 (최대 200자, 선택 사항)|Сообщение заявки (до 200 символов, необязательно)
申请说明最多 200 字|Request messages are limited to 200 characters|申請メッセージは200文字以内です|요청 메시지는 최대 200자입니다|Сообщение заявки — до 200 символов
你们已经是好友|You are already friends|すでに友だちです|이미 친구입니다|Вы уже друзья
暂无联系人，请先添加好友|No contacts yet. Add a friend first.|連絡先はありません。友だちを追加してください|연락처가 없습니다. 먼저 친구를 추가하세요|Контактов пока нет. Добавьте друга
暂无通知|No notifications|通知はありません|알림 없음|Нет уведомлений
选择通知查看详情|Select a notification to view details|通知を選んで詳細を表示|알림을 선택하여 자세히 보기|Выберите уведомление
刷新通知|Refresh notices|通知を更新|알림 새로고침|Обновить уведомления
加载更多|Load more|さらに読み込む|더 보기|Загрузить ещё
向 {name} 发起好友申请|Friend request sent to {name}|{name} に友だち申請|{name}에게 친구 요청 보냄|Заявка в друзья для {name}
{name} 请求添加你为好友|{name} wants to add you as a friend|{name} から友だち申請|{name}님의 친구 요청|{name} хочет добавить вас в друзья
等待对方处理|Waiting for their response|相手の返答を待っています|상대방 응답 대기|Ожидание ответа
等待你处理|Waiting for your response|あなたの返答を待っています|내 응답 대기|Ожидает вашего ответа
已通过|Accepted|承認済み|수락됨|Принято
已拒绝|Declined|拒否済み|거절됨|Отклонено
同意|Accept|承認|수락|Принять
拒绝|Decline|拒否|거절|Отклонить
好友申请已发送|Friend request sent|友だち申請を送信しました|친구 요청을 보냈습니다|Заявка отправлена
好友申请已处理|Friend request processed|友だち申請を処理しました|친구 요청을 처리했습니다|Заявка обработана
群通知 · {name}|Group notice · {name}|グループ通知 · {name}|그룹 알림 · {name}|Уведомление группы · {name}
{name} 创建了群聊|{name} created the group|{name} がグループを作成|{name}님이 그룹을 만들었습니다|{name} создал(а) группу
{name} 加入了群聊|{name} joined the group|{name} がグループに参加|{name}님이 그룹에 참여했습니다|{name} присоединился(-ась) к группе
你已加入群聊|You joined the group|グループに参加しました|그룹에 참여했습니다|Вы присоединились к группе
AI 帮我回复|AI replies|AI返信|AI 답장|Ответы с ИИ
帮我回复|Help me reply|返信を作成|답장 도우미|Помочь с ответом
严肃|Serious|真面目|진지함|Серьёзный
俏皮|Playful|お茶目|발랄함|Игривый
调侃|Teasing|軽い冗談|장난스러움|Поддразнивающий
讽刺|Sarcastic|皮肉|풍자|Саркастичный
幽默|Humorous|ユーモア|유머|Юмористический
文艺|Literary|文学的|문학적|Литературный
自定义|Custom|カスタム|사용자 지정|Свой стиль
会话选项|Conversation options|会話のオプション|대화 옵션|Параметры чата
使用默认聊天背景|Use default chat background|既定の背景を使う|기본 채팅 배경 사용|Стандартный фон чата
读取上下文，生成可编辑的回复草稿|Read context and draft an editable reply|会話から編集可能な返信を作成|대화 맥락으로 편집 가능한 답장 생성|Создать редактируемый ответ по контексту
启用 60 秒自动回复|Enable replies after 60 seconds|60秒後の自動返信を有効化|60초 후 자동 답장 사용|Включить автоответ через 60 секунд
仅处理指定联系人的私聊；连续来信合并计时，手动回复会取消。|Selected direct chats only. New messages restart the timer; a manual reply cancels it.|指定相手の個別チャットのみ。新着で再計時、手動返信で取消。|지정한 개인 채팅만 처리합니다. 새 메시지는 타이머를 재시작하고 수동 답장은 취소합니다.|Только выбранные личные чаты. Новое сообщение сбрасывает таймер; ручной ответ отменяет его.
客户端需保持在线运行；断线或退出会取消计时。|Keep this client running and connected; disconnecting or signing out cancels timers.|クライアントを起動・接続してください。切断やログアウトで取消。|클라이언트를 실행하고 연결해 두세요. 연결 해제 또는 로그아웃하면 취소됩니다.|Клиент должен работать и быть в сети. Отключение или выход отменяет таймеры.
匹配昵称（用逗号分隔）|Match nicknames (comma-separated)|対象の名前（カンマ区切り）|일치할 닉네임 (쉼표로 구분)|Имена для сопоставления (через запятую)
额外指定联系人|Additional contacts|追加の連絡先|추가 연락처|Дополнительные контакты
自动回复内容|Automatic reply text|自動返信の内容|자동 답장 내용|Текст автоответа
回复内容需为 1～5000 字|Reply must contain 1–5000 characters|返信は1～5000文字です|답장은 1~5000자여야 합니다|Ответ должен содержать 1–5000 символов
自动回复已提交|Automatic reply submitted|自動返信を送信しました|자동 답장을 제출했습니다|Автоответ отправлен
回复风格|Reply style|返信スタイル|답장 스타일|Стиль ответа
自定义提示词（可选，最多 1000 字）|Custom instructions (optional, up to 1000 characters)|追加指示（任意、1000文字まで）|사용자 지시 (선택, 최대 1000자)|Свои инструкции (необязательно, до 1000 символов)
读取当前会话最近 40 条记录；生成结果仅作为草稿，不会自动发送。|Uses the latest 40 messages in this chat. Drafts are never sent automatically.|この会話の最新40件を使用。生成結果は下書きで、自動送信しません。|이 대화의 최근 40개 메시지를 사용합니다. 생성된 초안은 자동 전송되지 않습니다.|Используются последние 40 сообщений этого чата. Черновик не отправляется автоматически.
填入草稿|Insert into draft|下書きに挿入|초안에 넣기|Вставить в черновик
生成回复|Generate reply|返信を生成|답장 생성|Создать ответ
自动回复设置|Automatic reply settings|自動返信の設定|자동 답장 설정|Настройки автоответа
请连接服务器后生成回复|Connect before generating a reply|接続後に返信を生成してください|연결 후 답장을 생성하세요|Подключитесь для создания ответа
请填写有效的自定义提示词（最多 1000 字）|Enter valid custom instructions (up to 1000 characters)|有効な指示を1000文字以内で入力してください|유효한 지시를 최대 1000자로 입력하세요|Введите инструкции (до 1000 символов)
正在生成回复…|Generating reply…|返信を生成中…|답장 생성 중…|Создание ответа…
回复已加入原会话草稿，点击发送后才会发出。|Added to the original chat draft. Press Send to send it.|元の会話の下書きに追加しました。送信操作で送られます。|원래 대화 초안에 추가했습니다. 보내기를 눌러야 전송됩니다.|Добавлено в черновик исходного чата. Для отправки нажмите «Отправить».
本地示例（未调用 LLM），可编辑后填入草稿。|Local example (no LLM call). Edit it before inserting.|ローカル例（LLM未使用）。編集して下書きに追加できます。|로컬 예시 (LLM 미사용). 편집 후 초안에 넣으세요.|Локальный пример (без вызова LLM). Можно отредактировать и вставить.
回复已生成，可编辑后填入草稿。|Reply generated. Edit it and insert into your draft.|返信を生成しました。編集して下書きに追加できます。|답장을 생성했습니다. 편집 후 초안에 넣으세요.|Ответ создан. Можно отредактировать и вставить в черновик.
生成回复失败|Reply generation failed|返信の生成に失敗|답장 생성 실패|Не удалось создать ответ
生成回复失败，请稍后重试；聊天内容和草稿未改动。|Reply generation failed. Try again; your chat and draft are unchanged.|返信生成に失敗しました。会話と下書きは変更されていません。|답장 생성에 실패했습니다. 대화와 초안은 변경되지 않았습니다.|Не удалось создать ответ. Чат и черновик не изменены.
已有回复草稿正在生成，请稍候|A reply draft is already being generated. Please wait.|返信の下書きを生成中です。お待ちください。|이미 답장 초안을 생성 중입니다. 기다려 주세요.|Черновик уже создаётся. Подождите.
回复模型暂不可用|Reply model is unavailable|返信モデルは現在利用できません|답장 모델을 사용할 수 없습니다|Модель ответа недоступна
请填写自定义提示词|Enter custom instructions|カスタム指示を入力してください|사용자 지시를 입력하세요|Введите свои инструкции
自定义提示词最多 1000 字|Custom instructions may contain up to 1000 characters|カスタム指示は1000文字以内です|사용자 지시는 최대 1000자입니다|Свои инструкции: до 1000 символов
回复风格无效|Invalid reply style|返信スタイルが無効です|잘못된 답장 스타일|Недопустимый стиль ответа
生成回复超时，请重试|Reply generation timed out. Try again.|返信生成がタイムアウトしました。再試行してください|답장 생성 시간이 초과되었습니다. 다시 시도하세요|Время ожидания ответа истекло. Повторите попытку.
设置|Settings|設定|설정|Настройки
账户与存储|Account & storage|アカウントと保存|계정 및 저장소|Аккаунт и хранение
语言|Language|言語|언어|Язык
关于AI-Chatroom|About AI-Chatroom|AI-Chatroomについて|AI-Chatroom 정보|Об AI-Chatroom
个人资料|My profile|プロフィール|내 프로필|Мой профиль
用户资料|User profile|ユーザー情報|사용자 프로필|Профиль пользователя
消息|Messages|メッセージ|메시지|Сообщения
联系人|Contacts|連絡先|연락처|Контакты
在线用户列表|Online users|オンラインユーザー|온라인 사용자 목록|Пользователи в сети
在线人数：{count}|Online: {count}|オンライン：{count}人|온라인: {count}명|В сети: {count}
暂无在线用户|No users online|オンラインユーザーはいません|온라인 사용자가 없습니다|Нет пользователей в сети
群聊|Groups|グループ|그룹|Группы
助手|Assistant|アシスタント|도우미|Ассистент
会话列表|Conversations|会話一覧|대화 목록|Диалоги
按首字母排序|Alphabetical|名前順|가나다 / 알파벳순|По алфавиту
会话信息|Conversation info|会話情報|대화 정보|Информация о чате
账号|Account number|アカウント番号|계정 번호|Номер аккаунта
账号 / 原用户名|Account number / legacy username|アカウント番号 / 旧ユーザー名|계정 번호 / 기존 사용자 이름|Номер аккаунта / прежнее имя
账号由系统自动分配|Your account number is assigned automatically|アカウント番号は自動で発行されます|계정 번호는 자동으로 발급됩니다|Номер аккаунта назначается автоматически
账号：{account}|Account: {account}|アカウント：{account}|계정: {account}|Аккаунт: {account}
复制账号|Copy account number|番号をコピー|계정 번호 복사|Копировать номер
昵称|Display name|表示名|닉네임|Отображаемое имя
密码|Password|パスワード|비밀번호|Пароль
密码 · 6–128 个字符|Password · 6–128 characters|パスワード · 6～128文字|비밀번호 · 6~128자|Пароль · 6–128 символов
密码 · 演示模式可留空|Password · optional in demo|パスワード · デモは空欄可|비밀번호 · 데모에서는 생략 가능|Пароль · необязателен в демо
登录 AI-Chatroom|Sign in to AI-Chatroom|AI-Chatroomにログイン|AI-Chatroom 로그인|Вход в AI-Chatroom
欢迎回来|Welcome back|おかえりなさい|다시 오신 것을 환영합니다|С возвращением
创建新账号|Create an account|アカウントを作成|새 계정 만들기|Создать аккаунт
注册账号|Create account|新規登録|회원가입|Регистрация
注册并进入聊天室|Create account & continue|登録してチャットへ|가입하고 입장|Создать аккаунт и войти
返回登录|Back to sign in|ログインに戻る|로그인으로 돌아가기|Назад ко входу
进入聊天室|Sign in|ログイン|입장|Войти
创建成功后自动进入公共聊天室。|Join the public room after registration.|登録後、公開チャットに参加します。|가입 후 공개 채팅방에 입장합니다.|После регистрации откроется общий чат.
首次使用请选择下方的「注册账号」。|New here? Create an account below.|初めての方は新規登録してください。|처음이라면 아래에서 가입하세요.|Впервые здесь? Создайте аккаунт ниже.
小组群聊与私聊|Group chats and private messages|グループと個別のチャット|그룹 채팅과 개인 메시지|Групповые и личные чаты
团队成员|Our team|チームメンバー|팀원|Наша команда
计算机网络课程设计  ·  客户端|Computer Networks · Desktop client|コンピュータネットワーク · クライアント|컴퓨터 네트워크 · 클라이언트|Компьютерные сети · Клиент
运行方式|Connection mode|接続モード|연결 모드|Режим подключения
小组服务器|Chat server|チャットサーバー|채팅 서버|Сервер чата
演示模式 · 无需服务器|Demo · no server needed|デモ · サーバー不要|데모 · 서버 불필요|Демо · сервер не нужен
连接设置|Connection settings|接続設定|연결 설정|Параметры подключения
服务器地址|Server address|サーバーアドレス|서버 주소|Адрес сервера
端口|Port|ポート|포트|Порт
查找记录/聊天对象|Search messages or contacts|記録・連絡先を検索|기록 / 대화 상대 검색|Поиск сообщений и контактов
查找记录|Search history|履歴を検索|기록 검색|Поиск по истории
搜索记录|Search history|履歴を検索|기록 검색|Поиск по истории
聊天记录|Messages|メッセージ履歴|채팅 기록|История сообщений
搜索中…|Searching…|検索中…|검색 중…|Поиск…
没有匹配的结果|No results found|一致する結果がありません|검색 결과가 없습니다|Ничего не найдено
没有匹配的聊天对象|No matching contacts|一致する連絡先がありません|일치하는 연락처가 없습니다|Контакты не найдены
没有匹配的消息|No matching messages|一致するメッセージがありません|일치하는 메시지가 없습니다|Сообщения не найдены
暂无聊天记录|No messages yet|メッセージはまだありません|아직 메시지가 없습니다|Пока нет сообщений
暂无简介|No biography yet|自己紹介は未設定です|소개가 없습니다|Описание не указано
选择一个会话|Select a conversation|会話を選択|대화를 선택하세요|Выберите диалог
选择联系人查看资料|Select a contact to view their profile|連絡先を選んで情報を表示|연락처를 선택하여 프로필 보기|Выберите контакт для просмотра профиля
选择群聊查看资料|Select a group to view its details|グループを選んで情報を表示|그룹을 선택하여 정보 보기|Выберите группу для просмотра информации
发消息|Send message|メッセージを送信|메시지 보내기|Написать
进入群聊|Open group chat|グループを開く|그룹 채팅 열기|Открыть группу
群组资料|Group details|グループ情報|그룹 정보|Информация о группе
群账号：{account}|Group ID: {account}|グループID：{account}|그룹 ID: {account}|ID группы: {account}
成员：{count}|Members: {count}|メンバー：{count}人|멤버: {count}명|Участники: {count}
简介|Biography|自己紹介|소개|О себе
简介：|Bio: |自己紹介：|소개: |О себе: 
简介（最多 200 字）|Biography (up to 200 characters)|自己紹介（200文字まで）|소개 (최대 200자)|О себе (до 200 символов)
上传头像|Upload avatar|画像をアップロード|프로필 사진 업로드|Загрузить аватар
选择头像|Choose avatar|画像を選択|프로필 사진 선택|Выбрать аватар
选择本地图片|Choose an image|画像を選択|이미지 선택|Выбрать изображение
保存资料|Save profile|保存|프로필 저장|Сохранить профиль
保存设置|Save settings|設定を保存|설정 저장|Сохранить настройки
设置已保存|Settings saved|設定を保存しました|설정이 저장되었습니다|Настройки сохранены
个人资料已保存。|Profile saved.|プロフィールを保存しました。|프로필이 저장되었습니다.|Профиль сохранён.
头像与个人资料|Avatar & profile|画像とプロフィール|프로필 사진 및 정보|Аватар и профиль
保留本机离线待发消息|Save pending offline messages on this device|未送信メッセージを端末に保存|이 기기에 오프라인 발신 메시지 저장|Сохранять неотправленные сообщения на устройстве
保留本机聊天记录|Save chat history on this device|履歴を端末に保存|이 기기에 채팅 기록 저장|Сохранять историю на устройстве
关闭保存会清除此账号的本机缓存；服务器记录不会删除。|Turning this off clears this account’s local cache. Server history is retained.|オフにするとこの端末のキャッシュを消去します。サーバーの履歴は残ります。|끄면 이 계정의 로컬 캐시가 지워집니다. 서버 기록은 유지됩니다.|Отключение удалит локальный кэш этого аккаунта. История на сервере сохранится.
当前会话中的消息仍可使用，退出后不再保留。|Messages remain available in this session but are not retained after exit.|このセッションでは表示できますが、終了後は保存されません。|현재 세션에서는 사용할 수 있지만 종료 후 저장되지 않습니다.|Сообщения доступны в текущем сеансе, но не сохраняются после выхода.
退出登录|Sign out|ログアウト|로그아웃|Выйти из аккаунта
界面语言|Interface language|表示言語|인터페이스 언어|Язык интерфейса
仅系统界面和提示切换语言，昵称、简介及消息保持原样。|Only system labels and notices are translated. Names, biographies and messages stay unchanged.|システム表示だけを翻訳します。名前・自己紹介・メッセージは変更しません。|시스템 UI와 안내만 번역합니다. 닉네임, 소개, 메시지는 그대로 유지됩니다.|Переводятся только системные надписи. Имена, описания и сообщения не изменяются.
应用语言|Apply language|言語を適用|언어 적용|Применить язык
版本：{version}|Version: {version}|バージョン：{version}|버전: {version}|Версия: {version}
检查更新|Check for updates|更新を確認|업데이트 확인|Проверить обновления
GitHub 更新源尚未配置|GitHub update source is not configured yet|GitHubの更新元は未設定です|GitHub 업데이트 소스가 아직 설정되지 않았습니다|Источник обновлений GitHub ещё не настроен
置顶聊天|Pin conversation|会話をピン留め|대화 고정|Закрепить чат
取消置顶|Unpin conversation|ピン留めを解除|고정 해제|Открепить чат
不显示该聊天|Hide conversation|会話を非表示|대화 숨기기|Скрыть чат
聊天已隐藏，可通过搜索找到；聊天记录未删除。|Conversation hidden. Find it with search; history is retained.|会話を非表示にしました。検索で表示でき、履歴は残っています。|대화를 숨겼습니다. 검색으로 찾을 수 있으며 기록은 유지됩니다.|Чат скрыт. Его можно найти поиском; история сохранена.
更换聊天背景|Change chat background|チャット背景を変更|채팅 배경 변경|Изменить фон чата
使用默认背景|Use default background|標準の背景に戻す|기본 배경 사용|Фон по умолчанию
背景已更新|Background updated|背景を変更しました|배경이 변경되었습니다|Фон обновлён
同步记录|Sync history|履歴を同期|기록 동기화|Синхронизировать историю
刷新记录|Refresh history|履歴を更新|기록 새로고침|Обновить историю
表情|Emoji|絵文字|이모지|Эмодзи
自定义表情将在素材就绪后加入|Custom emoji will be added when assets are ready|素材の準備後にカスタム絵文字を追加します|소재가 준비되면 사용자 이모지를 추가합니다|Свои эмодзи будут добавлены после подготовки изображений
发送|Send|送信|보내기|Отправить
匿名发送|Send anonymously|匿名で送信|익명으로 보내기|Отправить анонимно
模拟 Agent 不可用|Simulate unavailable Agent|Agent停止をシミュレート|Agent 사용 불가 시뮬레이션|Имитировать недоступность Agent
模拟断线|Simulate disconnect|切断をシミュレート|연결 끊기 시뮬레이션|Имитировать отключение
重新连接|Reconnect|再接続|다시 연결|Переподключиться
正在重连…|Reconnecting…|再接続中…|다시 연결 중…|Переподключение…
AGENT / 讨论助手|AGENT / Discussion assistant|AGENT / 会話アシスタント|AGENT / 대화 도우미|AGENT / Помощник обсуждения
会话任务|Conversation tasks|会話タスク|대화 작업|Задачи чата
总结当前讨论|Summarize discussion|会話を要約|대화 요약|Подвести итоги
提取待办事项|Extract action items|タスクを抽出|할 일 추출|Выделить задачи
成员列表|Member list|メンバー一覧|멤버 목록|Список участников
讨论助手|Discussion assistant|会話アシスタント|대화 도우미|Помощник обсуждения
在线|Online|オンライン|온라인|В сети
离线|Offline|オフライン|오프라인|Не в сети
连接观察|Connection|接続状態|연결 상태|Соединение
等待任务|Ready for a task|タスク待機中|작업 대기 중|Готов к задаче
尚未连接|Not connected|未接続|연결되지 않음|Нет подключения
正在连接…|Connecting…|接続中…|연결 중…|Подключение…
已连接，正在验证账号…|Connected. Signing in…|接続済み。認証中…|연결됨. 로그인 중…|Подключено. Вход…
● 已连接服务器|● Connected|● 接続済み|● 연결됨|● Подключено
● 演示连接|● Demo connection|● デモ接続|● 데모 연결|● Демо-соединение
○ 已断开连接|○ Disconnected|○ 切断済み|○ 연결 끊김|○ Отключено
连接已断开|Disconnected|接続が切れました|연결이 끊어졌습니다|Соединение разорвано
已退出登录。|Signed out.|ログアウトしました。|로그아웃했습니다.|Вы вышли из аккаунта.
已重新连接，正在同步当前会话。|Reconnected. Syncing this conversation.|再接続しました。会話を同期中です。|다시 연결됨. 현재 대화 동기화 중.|Соединение восстановлено. Синхронизация чата.
已断开当前客户端连接。|This client has been disconnected.|このクライアントを切断しました。|현재 클라이언트의 연결을 끊었습니다.|Этот клиент отключён.
已登录。消息确认不等于对方已读。|Signed in. Delivery confirmation does not mean read.|ログイン済み。送信確認は既読を意味しません。|로그인됨. 전송 확인은 읽음 표시가 아닙니다.|Вход выполнен. Подтверждение доставки не означает прочтение.
当前为独立演示；AI 示例不代表真实工具执行。|Standalone demo. AI examples do not execute real tools.|独立したデモです。AI例は実際のツールを実行しません。|독립 데모입니다. AI 예시는 실제 도구를 실행하지 않습니다.|Автономное демо. Примеры AI не выполняют реальные инструменты.
本地演示 · 消息和 AI 回复为样例|Local demo · sample messages and AI replies|ローカルデモ · メッセージとAI応答はサンプル|로컬 데모 · 메시지와 AI 답변은 예시|Локальное демо · сообщения и ответы AI являются примерами
本地演示：Agent 结果为样例文本。|Demo: Agent responses are sample text.|デモ：Agentの応答はサンプルです。|데모: Agent 답변은 예시입니다.|Демо: ответы Agent — примеры.
在输入框发送 @Agent 任务，或点下方快捷任务。|Type @Agent and a task, or use a shortcut below.|@Agentとタスクを入力するか、下のボタンを選んでください。|@Agent와 작업을 입력하거나 아래 바로가기를 사용하세요.|Введите @Agent и задачу или выберите действие ниже.
直接向 Agent 提问|Ask Agent directly|Agentに直接質問|Agent에게 바로 질문|Задать вопрос Agent
暂无聊天记录|No messages yet|メッセージはまだありません|아직 메시지가 없습니다|Пока нет сообщений
从一句问候开始这段对话。|Start this conversation with a hello.|あいさつから会話を始めましょう。|인사로 대화를 시작하세요.|Начните этот разговор с приветствия.
未命名|Unnamed|名前なし|이름 없음|Без имени
未知用户|Unknown user|不明なユーザー|알 수 없는 사용자|Неизвестный пользователь
等待发送|Waiting to send|送信待ち|발신 대기|Ожидает отправки
等待联网|Waiting for connection|接続待ち|연결 대기|Ожидает подключения
发送中|Sending|送信中|전송 중|Отправка
服务端已确认|Server confirmed|サーバー確認済み|서버 확인됨|Подтверждено сервером
已保存离线留言|Offline message saved|オフラインメッセージ保存済み|오프라인 메시지 저장됨|Офлайн-сообщение сохранено
发送失败|Failed to send|送信失敗|전송 실패|Ошибка отправки
结果未知|Result unknown|結果不明|결과 알 수 없음|Результат неизвестен
等待服务端确认。|Waiting for server confirmation.|サーバーの確認待ちです。|서버 확인 대기 중.|Ожидание подтверждения сервера.
已加入待发队列，重连后自动发送。|Queued. Will send after reconnection.|キューに保存しました。再接続後に送信します。|대기열에 추가됨. 다시 연결되면 전송합니다.|В очереди. Будет отправлено после подключения.
当前离线，显示本机已有记录。重连后会同步最近的聊天记录。|Offline. Showing local history; recent messages will sync after reconnection.|オフラインのため端末の履歴を表示しています。再接続後に同期します。|오프라인입니다. 로컬 기록을 표시하며 다시 연결되면 동기화합니다.|Нет сети. Показана локальная история; после подключения данные синхронизируются.
历史记录已加载。|History loaded.|履歴を読み込みました。|기록을 불러왔습니다.|История загружена.
正在加载历史记录…|Loading history…|履歴を読み込み中…|기록 불러오는 중…|Загрузка истории…
正在搜索服务器记录…|Searching server history…|サーバーの履歴を検索中…|서버 기록 검색 중…|Поиск в истории сервера…
内容较多，可用关键词和日期查找更早的记录。|Use keywords and dates to find older messages.|キーワードと日付で以前の記録を検索できます。|키워드와 날짜로 이전 기록을 찾으세요.|Для поиска старых сообщений используйте слова и даты.
内容较多，请缩小日期或关键词范围|Too many results. Narrow the dates or keywords.|件数が多いため、日付やキーワードを絞ってください。|결과가 많습니다. 날짜나 키워드 범위를 줄이세요.|Слишком много результатов. Уточните даты или слова.
最多 500 条|Up to 500 messages|最大500件|최대 500개|До 500 сообщений
本机已保存记录|Local history|端末に保存した履歴|로컬에 저장된 기록|Локальная история
本地演示记录|Demo history|デモの履歴|데모 기록|История демо
查找|Search|検索|검색|Поиск
清除|Clear|クリア|지우기|Очистить
日期|Date|日付|날짜|Дата
至|to|～|~|до
YYYY-MM-DD，可留空|YYYY-MM-DD, optional|YYYY-MM-DD（省略可）|YYYY-MM-DD, 선택 사항|ГГГГ-ММ-ДД, необязательно
输入聊天记录关键词|Enter message keywords|履歴のキーワードを入力|기록 검색어 입력|Введите ключевые слова
查找当前会话 · 联网查服务器 / 离线查本机|Search this conversation · server online / local offline|現在の会話を検索 · 接続時はサーバー、切断時は端末|현재 대화 검색 · 온라인은 서버 / 오프라인은 로컬|Поиск в чате · онлайн на сервере / офлайн локально
VIP 字体样式  ▸|VIP text style  ▸|VIP文字スタイル  ▸|VIP 글꼴 스타일  ▸|Стиль текста VIP  ▸
VIP 字体样式  ▾|VIP text style  ▾|VIP文字スタイル  ▾|VIP 글꼴 스타일  ▾|Стиль текста VIP  ▾
加粗|Bold|太字|굵게|Жирный
斜体|Italic|斜体|기울임|Курсив
发光底|Glow|発光背景|발광 배경|Свечение
渐变|Gradient|グラデーション|그라데이션|Градиент
无样式|No style|スタイルなし|스타일 없음|Без стиля
纯色|Solid color|単色|단색|Однотонный
收起搜索|Hide search|検索を閉じる|검색 접기|Скрыть поиск
关闭|Close|閉じる|닫기|Закрыть
取消|Cancel|キャンセル|취소|Отмена
图片|Images|画像|이미지|Изображения
所有文件|All files|すべてのファイル|모든 파일|Все файлы
发起私聊|New private chat|新しい個別チャット|새 개인 채팅|Новый личный чат
+ 私聊|+ New chat|+ チャット|+ 새 채팅|+ Новый чат
Agent（私聊助手）|Agent (private assistant)|Agent（個別アシスタント）|Agent (개인 도우미)|Agent (личный помощник)
{name} 发来私信|Private message from {name}|{name}からのメッセージ|{name}님의 개인 메시지|Личное сообщение от {name}
查看私聊|Open chat|チャットを開く|대화 열기|Открыть чат
（离线）| (offline)|（オフライン）| (오프라인)| (офлайн)
匿名昵称待分配|Anonymous name pending|匿名名を割り当て中|익명 이름 할당 대기|Анонимное имя назначается
正在处理…|Processing…|処理中…|처리 중…|Обработка…
别名|Alias|別名|별칭|Псевдоним
同步聊天记录、会话和联系人信息|Sync messages, conversations and contacts|メッセージ・会話・連絡先を同期|메시지, 대화 및 연락처 동기화|Синхронизировать сообщения, чаты и контакты
从服务器同步当前会话记录|Sync this conversation from the server|この会話をサーバーから同期|서버에서 현재 대화 동기화|Синхронизировать этот чат с сервером
按关键词与日期搜索当前会话|Search this conversation by keywords and date|キーワードと日付で現在の会話を検索|키워드와 날짜로 현재 대화 검색|Поиск в чате по словам и дате
选择表情（可导入仓库中的 emoji 素材）|Choose an emoji|絵文字を選択|이모지 선택|Выбрать эмодзи
输入名字筛选聊天对象；按 Enter 查找当前会话记录|Search contacts and messages; press Enter to open a result|連絡先とメッセージを検索。Enterで結果を開く|연락처와 메시지 검색. Enter로 결과 열기|Поиск контактов и сообщений; Enter — открыть результат
对方的完整注册用户名（可以离线）|Recipient account number or legacy username (may be offline)|相手のアカウント番号または旧ユーザー名（オフライン可）|상대의 계정 번호 또는 기존 사용자 이름 (오프라인 가능)|Номер аккаунта или прежнее имя получателя (может быть офлайн)
撤回消息|Recall message|メッセージを取り消す|메시지 회수|Отозвать сообщение
撤回这条消息|Recall this message|このメッセージを取り消す|이 메시지 회수|Отозвать это сообщение
确定撤回这条消息吗？撤回后，其他成员也会看到撤回提示。|Recall this message? Other members will see a recall notice.|取り消しますか？他のメンバーにも取り消しが表示されます。|회수할까요? 다른 멤버에게도 회수 안내가 표시됩니다.|Отозвать сообщение? Другие участники увидят уведомление.
该消息已撤回|This message was recalled|このメッセージは取り消されました|이 메시지는 회수되었습니다|Сообщение отозвано
消息已撤回。|Message recalled.|メッセージを取り消しました。|메시지가 회수되었습니다.|Сообщение отозвано.
撤回成功。|Message recalled.|取り消しました。|회수했습니다.|Сообщение отозвано.
这条消息此前已经撤回。|This message was already recalled.|このメッセージは取り消し済みです。|이미 회수된 메시지입니다.|Это сообщение уже отозвано.
已提交撤回请求，等待服务器确认。|Recall requested. Waiting for confirmation.|取り消しを要求しました。確認待ちです。|회수를 요청했습니다. 서버 확인 대기 중.|Запрос отзыва отправлен. Ожидается подтверждение.
请连接服务器后再撤回消息。|Connect to the server to recall messages.|サーバーに接続してから取り消してください。|서버에 연결한 후 회수하세요.|Подключитесь к серверу для отзыва сообщения.
已提交 Agent 任务。|Agent task submitted.|Agentにタスクを送信しました。|Agent 작업을 제출했습니다.|Задача отправлена Agent.
Agent 正在处理…|Agent is working…|Agentが処理中…|Agent 처리 중…|Agent выполняет задачу…
任务已完成|Task completed|タスク完了|작업 완료|Задача выполнена
演示结果已返回|Demo result received|デモの結果を受信|데모 결과 수신됨|Результат демо получен
任务失败 · 普通聊天可继续|Task failed · chat remains available|タスク失敗 · チャットは使用できます|작업 실패 · 일반 채팅은 계속 가능|Задача не выполнена · чат доступен
任务超时 · 普通聊天可继续|Task timed out · chat remains available|タイムアウト · チャットは使用できます|작업 시간 초과 · 일반 채팅은 계속 가능|Время задачи истекло · чат доступен
连接中断 · 任务结果未知|Connection lost · task result unknown|接続切断 · タスク結果は不明|연결 끊김 · 작업 결과 알 수 없음|Связь потеряна · результат задачи неизвестен
请先重新连接服务器。|Reconnect to the server first.|先にサーバーへ再接続してください。|먼저 서버에 다시 연결하세요.|Сначала подключитесь к серверу.
Agent 任务需要联网。重新连接后可发送这条指令。|Agent tasks require a connection. Reconnect to send this request.|Agentには接続が必要です。再接続して送信してください。|Agent 작업에는 연결이 필요합니다. 다시 연결한 후 보내세요.|Для Agent нужно подключение. Подключитесь и отправьте запрос.
当前会话已有 Agent 任务，请等待结果后再试。|An Agent task is already running in this conversation.|この会話ではAgentが処理中です。|현재 대화에서 Agent 작업이 진행 중입니다.|В этом чате уже выполняется задача Agent.
请在 @Agent 后输入任务。|Enter a task after @Agent.|@Agentの後にタスクを入力してください。|@Agent 뒤에 작업을 입력하세요.|Введите задачу после @Agent.
消息不能为空，最多 5000 个字符。|Messages must contain 1–5000 characters.|メッセージは1～5000文字で入力してください。|메시지는 1~5000자여야 합니다.|Сообщение должно содержать 1–5000 символов.
昵称长度应为 1～24 个字符。|Display names must contain 1–24 characters.|表示名は1～24文字です。|닉네임은 1~24자여야 합니다.|Имя должно содержать 1–24 символа.
简介不能超过 200 个字符。|Biography must not exceed 200 characters.|自己紹介は200文字までです。|소개는 최대 200자입니다.|Описание не должно превышать 200 символов.
头像仅支持 PNG/JPG，且处理后不能超过约 300 KB。|Use a PNG/JPG avatar under about 300 KB after processing.|PNG/JPGを使用してください。処理後は約300KBまでです。|PNG/JPG를 사용하세요. 처리 후 약 300KB 이하여야 합니다.|Используйте PNG/JPG размером около 300 КБ после обработки.
请填写有效地址和 1–65535 范围内的端口。|Enter a valid server address and a port from 1 to 65535.|有効なアドレスと1～65535のポートを入力してください。|유효한 주소와 1~65535 범위의 포트를 입력하세요.|Введите адрес сервера и порт от 1 до 65535.
请求失败|Request failed|要求に失敗しました|요청 실패|Ошибка запроса
服务器记录|Server history|サーバー履歴|서버 기록|История сервера
{count} 条匹配 · {limit}|{count} matches · {limit}|{count}件一致 · {limit}|{count}개 일치 · {limit}|Совпадений: {count} · {limit}
另有 {count} 位成员|{count} more members|ほか{count}人|추가 멤버 {count}명|Ещё участников: {count}
用户名不能为空，且最多 32 个字符。|Enter an account or username of up to 32 characters.|アカウントまたはユーザー名を32文字以内で入力してください。|계정 또는 사용자 이름을 32자 이내로 입력하세요.|Введите аккаунт или имя длиной до 32 символов.
用户名需要 2–24 个字符，可用汉字、字母、数字、点、下划线和短横线。|Use an account number or a valid legacy username (2–24 characters).|アカウント番号または有効な旧ユーザー名（2～24文字）を入力してください。|계정 번호 또는 유효한 기존 사용자 이름 (2~24자)을 입력하세요.|Введите номер аккаунта или допустимое прежнее имя (2–24 символа).
密码需要 6–128 个字符，当前 {count} 个。|Password must contain 6–128 characters; current length: {count}.|パスワードは6～128文字です。現在は{count}文字です。|비밀번호는 6~128자여야 합니다. 현재 {count}자입니다.|Пароль должен содержать 6–128 символов; сейчас: {count}.
消息未提交，内容已保留在输入框。|Message not sent. Your draft is retained.|送信していません。入力内容は残っています。|메시지를 제출하지 못했습니다. 초안은 유지됩니다.|Сообщение не отправлено. Черновик сохранён.
消息确认超时，重连后会继续发送。|Confirmation timed out. Sending resumes after reconnection.|確認がタイムアウトしました。再接続後に送信します。|확인 시간이 초과되었습니다. 다시 연결되면 전송합니다.|Подтверждение не получено. Отправка продолжится после подключения.
请求超时，结果未知；未自动重发，以免产生重复消息。|Request timed out. It was not resent automatically to avoid duplicates.|要求がタイムアウトしました。重複防止のため自動再送していません。|요청 시간이 초과되었습니다. 중복을 피하기 위해 자동 재전송하지 않았습니다.|Время запроса истекло. Во избежание дубликатов автоматического повтора нет.
自动登录失败|Automatic sign-in failed|自動ログインに失敗しました|자동 로그인 실패|Ошибка автоматического входа
账号已创建。请登录：|Account created. Please sign in: |登録しました。ログインしてください：|계정이 생성되었습니다. 로그인하세요: |Аккаунт создан. Войдите: 
缺少 Pillow；请先安装 requirements.txt 后再上传头像。|Install requirements.txt to enable avatar uploads.|画像をアップロードするにはrequirements.txtをインストールしてください。|프로필 사진 업로드를 위해 requirements.txt를 설치하세요.|Для загрузки аватара установите зависимости из requirements.txt.
会话未能保存到本机：|Could not save conversation locally: |会話を端末に保存できません：|대화를 로컬에 저장할 수 없습니다: |Не удалось сохранить чат локально: 
搜索未完成：|Search failed: |検索できませんでした：|검색 실패: |Ошибка поиска: 
撤回请求未发送：|Recall request was not sent: |取り消し要求を送信できません：|회수 요청을 전송하지 못했습니다: |Запрос отзыва не отправлен: 
收到尚未支持的消息类型：|Unsupported message type: |未対応のメッセージ形式：|지원되지 않는 메시지 유형: |Неподдерживаемый тип сообщения: 
收到未处理的服务端消息：|Unhandled server message: |未処理のサーバーメッセージ：|처리되지 않은 서버 메시지: |Необработанное сообщение сервера: 
无法打开本机待发队列：|Could not open the local outbox: |端末の送信キューを開けません：|로컬 발신 대기열을 열 수 없습니다: |Не удалось открыть локальную очередь: 
本机聊天记录读取失败：|Could not read local history: |端末の履歴を読み込めません：|로컬 기록을 읽을 수 없습니다: |Не удалось прочитать локальную историю: 
聊天记录未能保存到本机：|Could not save history locally: |履歴を端末に保存できません：|기록을 로컬에 저장할 수 없습니다: |Не удалось сохранить историю локально: 
  点击「重新连接」重试。| Click Reconnect to try again.|「再接続」を選んでください。| 다시 연결을 눌러 재시도하세요.| Нажмите «Переподключиться».
连接或账号验证超时|Connection or sign-in timed out|接続または認証がタイムアウトしました|연결 또는 로그인 시간 초과|Время подключения или входа истекло
服务器暂时无法保存消息，待发消息已保留，重连后继续发送。|The server could not save the message. It stays queued for reconnection.|サーバーに保存できません。再接続まで送信キューに保持します。|서버에 저장하지 못했습니다. 다시 연결될 때까지 대기열에 유지합니다.|Сервер не смог сохранить сообщение. Оно остаётся в очереди до подключения.
日期请填写 YYYY-MM-DD，例如 2026-11-24。|Use YYYY-MM-DD, for example 2026-11-24.|日付はYYYY-MM-DD形式です（例：2026-11-24）。|날짜는 YYYY-MM-DD 형식으로 입력하세요 (예: 2026-11-24).|Используйте формат ГГГГ-ММ-ДД, например 2026-11-24.
开始日期不能晚于结束日期。|The start date must not be after the end date.|開始日は終了日以前にしてください。|시작 날짜는 종료 날짜보다 늦을 수 없습니다.|Начальная дата не может быть позже конечной.
服务端处理失败|Server request failed|サーバーの処理に失敗しました|서버 처리 실패|Ошибка обработки на сервере
账号验证失败|Sign-in failed|認証に失敗しました|로그인 실패|Ошибка входа
认证失败|Authentication failed|認証に失敗しました|인증 실패|Ошибка аутентификации
用户名或密码错误|Incorrect account or password|アカウントまたはパスワードが違います|계정 또는 비밀번호가 올바르지 않습니다|Неверный аккаунт или пароль
用户名已存在|Username already exists|ユーザー名は使用済みです|이미 사용 중인 사용자 이름입니다|Имя пользователя уже занято
注册成功，正在登录…|Registered. Signing in…|登録しました。ログイン中…|가입 완료. 로그인 중…|Регистрация завершена. Вход…
注册成功，可以登录了。|Account created. You can sign in.|登録しました。ログインできます。|계정이 생성되었습니다. 로그인할 수 있습니다.|Аккаунт создан. Можно войти.
注册成功，账号：{account}|Account created: {account}|登録完了。アカウント：{account}|가입 완료. 계정: {account}|Аккаунт создан: {account}
已登录 · 账号：{account}|Signed in · Account: {account}|ログイン済み · アカウント：{account}|로그인됨 · 계정: {account}|Вход выполнен · Аккаунт: {account}
操作未完成，请重试。|The operation could not be completed. Please try again.|操作を完了できませんでした。再試行してください。|작업을 완료하지 못했습니다. 다시 시도하세요.|Не удалось завершить действие. Повторите попытку.
离线留言已保存，对方上线后会收到。|Offline message saved. It will be delivered when the recipient connects.|保存しました。相手が接続すると届きます。|오프라인 메시지가 저장되었습니다. 상대가 접속하면 전달됩니다.|Сообщение сохранено и будет доставлено после входа получателя.
搜索关键词最多 5000 个字符。|Search keywords are limited to 5000 characters.|検索語は5000文字までです。|검색어는 최대 5000자입니다.|Поисковый запрос ограничен 5000 символами.
搜索超时，请重试|Search timed out. Try again.|検索がタイムアウトしました。|검색 시간이 초과되었습니다. 다시 시도하세요.|Время поиска истекло. Повторите попытку.
搜索失败，可修改条件后重试|Search failed. Refine your query and retry.|検索に失敗しました。条件を変更してください。|검색에 실패했습니다. 조건을 수정하고 다시 시도하세요.|Поиск не удался. Измените запрос.
搜索已中断，可点查找搜索本机记录|Search interrupted. Local history can still be searched.|検索が中断しました。端末の履歴は検索できます。|검색이 중단되었습니다. 로컬 기록은 검색할 수 있습니다.|Поиск прерван. Локальная история доступна для поиска.
群聊空间 · 共同讨论与 Agent 协作|Group chat · discussion and Agent collaboration|グループチャット · Agentと共同作業|그룹 채팅 · 토론 및 Agent 협업|Групповой чат · Обсуждение и Agent
私聊空间 · 消息按会话独立显示|Private chat · messages stay in this conversation|個別チャット · 会話ごとに表示|개인 채팅 · 대화별 메시지 표시|Личный чат · Сообщения этого диалога
Enter 发送 · Shift+Enter 换行|Enter to send · Shift+Enter for a new line|Enterで送信 · Shift+Enterで改行|Enter 전송 · Shift+Enter 줄바꿈|Enter — отправить · Shift+Enter — новая строка
（离线）| (offline)|（オフライン）| (오프라인)| (офлайн)
我：|Me: |自分：|나: |Я: 
'''

CATALOGS = {language: {} for language in LANGUAGES}
for line in ROWS.strip().splitlines():
    parts = line.split('|')
    if len(parts) != 5:
        raise ValueError('Invalid translation catalog row: ' + line)
    for language, value in zip(('zh_CN', 'en', 'ja', 'ko', 'ru'), parts):
        CATALOGS[language][parts[0]] = value

REVERSE = {value: key for catalog in CATALOGS.values() for key, value in catalog.items() if '{' not in value}
FORMATS = []
for source, text in CATALOGS['en'].items():
    if '{' not in source:
        continue
    for catalog in CATALOGS.values():
        translated = catalog[source]
        names = re.findall(r'\{(\w+)\}', translated)
        pattern = re.escape(translated)
        for name in names:
            pattern = pattern.replace(re.escape('{' + name + '}'), '(.*?)', 1)
        FORMATS.append((re.compile('^' + pattern + '$'), source, names))


class Translator:
    def __init__(self, language='zh_CN'):
        self.language = language if language in LANGUAGES else 'zh_CN'

    def text(self, value, **values):
        value = str(value)
        value = REVERSE.get(value, value)
        if not values and value not in CATALOGS['zh_CN']:
            for pattern, source, names in FORMATS:
                found = pattern.fullmatch(value)
                if found:
                    return CATALOGS[self.language][source].format(**dict(zip(names, found.groups())))
        result = CATALOGS[self.language].get(value, value)
        if result == value and self.language != 'zh_CN':
            counter = re.fullmatch(r'(\d+)/5000 字  ·  Enter 发送 / Shift\+Enter 换行', value)
            if counter:
                result = counter[1] + '/5000 · ' + self.text('Enter 发送 · Shift+Enter 换行')
            elif found := re.fullmatch(r'(服务器记录|本机已保存记录|本地演示记录) · 最近 (\d+) 条匹配 · (.*)', value):
                result = self.text(found[1]) + ' · ' + self.text('{count} 条匹配 · {limit}', count=found[2], limit=self.text(found[3]))
            elif re.fullmatch(r'[^·]+ · #[A-Fa-f0-9]{6}', value):
                names, color = value.split(' · ', 1)
                result = '+'.join(self.text(part) for part in names.split('+')) + ' · ' + color
            else:
                # Structured system notices may concatenate known fragments and numbers.
                for chinese in sorted(CATALOGS[self.language], key=len, reverse=True):
                    if len(chinese) >= 5 and chinese in result:
                        result = result.replace(chinese, CATALOGS[self.language][chinese])
        return result.format(**values) if values else result


import tkinter as tk


class SystemStringVar(tk.StringVar):
    def __init__(self, master, translate, value=''):
        self.translate = translate
        self.source_value = value
        super().__init__(master, value=translate(value))

    def set(self, value):
        self.source_value = value
        super().set(self.translate(value))

    def refresh(self):
        super().set(self.translate(self.source_value))
