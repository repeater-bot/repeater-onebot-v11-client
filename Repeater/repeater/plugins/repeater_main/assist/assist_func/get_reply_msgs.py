from nonebot.adapters.onebot.v11 import Bot, MessageEvent, Message
from nonebot.adapters.onebot.v11.exception import ActionFailed
from .get_message_event import get_message_event
from .get_message_history import get_group_message_history, get_private_message_history
from .make_message_event import make_message_event
from ...logger import logger

async def _get_reply_from_history(bot: Bot, event: MessageEvent, message_id: int) -> MessageEvent | None:
    """get_msg 查不到时的退路：拿 message_id 当起点查历史消息。

    有的实现端（如 NeroNet）的 get_msg 对还存在的消息也会回 message not found，
    但 get_group_msg_history / get_friend_msg_history 以 message_id 为起点能取到
    （结果包含起点那条，一次最多 200 条）。取不到就返回 None。
    """

    try:
        if getattr(event, "message_type", None) == "group" and getattr(event, "group_id", None) is not None:
            history = await get_group_message_history(
                bot = bot,
                group_id = int(event.group_id),
                message_id = message_id,
                count = 1
            )
        else:
            history = await get_private_message_history(
                bot = bot,
                user_id = int(event.user_id),
                message_id = message_id,
                count = 1
            )
    except Exception:
        logger.exception(
            "Failed to get the quoted message {message_id} from history",
            message_id = message_id
        )
        return None

    for message in history:
        if message.message_id == message_id:
            return message
    return None

async def get_reply_msgs(bot: Bot, event: MessageEvent, args: Message) -> list[MessageEvent]:
    msgs: list[MessageEvent] = []
    if event.reply:
        message = event.reply.model_dump()
        return [make_message_event(bot, message)]
    else:
        if args:
            message = args
        else:
            message = event.message
            
        for msg in message:
            if msg.type == "reply":
                try:
                    msgs.append(
                        await get_message_event(bot, msg.data["id"])
                    )
                except ActionFailed as e:
                    # get_msg 查不到（已撤回 / 实现端查不到）时退回历史接口再试一次；
                    # 还取不到就当没有这条引用，别让一条取不到的消息把整批提交带崩
                    logger.warning(
                        "Failed to get the quoted message {message_id}: {e}",
                        message_id = msg.data.get("id"),
                        e = str(e)
                    )
                    fallback = await _get_reply_from_history(bot, event, int(msg.data["id"]))
                    if fallback is not None:
                        msgs.append(fallback)
        return msgs