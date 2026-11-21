package org.example.anam.companion

import java.io.ByteArrayOutputStream

object MmsPdu {

    private const val H_MESSAGE_TYPE = 0x8C
    private const val H_TRANSACTION_ID = 0x98
    private const val H_MMS_VERSION = 0x8D
    private const val H_FROM = 0x89
    private const val H_TO = 0x97
    private const val H_MESSAGE_CLASS = 0x8A
    private const val H_DELIVERY_REPORT = 0x86
    private const val H_READ_REPORT = 0x90
    private const val H_CONTENT_TYPE = 0x84

    private const val M_SEND_REQ = 0x80
    private const val MMS_VERSION_1_2 = 0x92
    private const val INSERT_ADDRESS_TOKEN = 0x81
    private const val CLASS_PERSONAL = 0x80
    private const val NO = 0x81

    private const val CT_MULTIPART_RELATED = 0xB3
    private const val CT_TEXT_PLAIN = 0x83
    private const val CT_IMAGE_JPEG = 0x9E

    private const val P_CHARSET = 0x81
    private const val P_NAME = 0x85
    private const val P_MR_TYPE = 0x89
    private const val P_MR_START = 0x8A
    private const val CHARSET_UTF8 = 0xEA

    private const val PH_CONTENT_LOCATION = 0x8E
    private const val PH_CONTENT_ID = 0xC0

    private const val SMIL = "<smil><head><layout><root-layout/>" +
        "<region id=\"Image\" top=\"0\" left=\"0\" height=\"80%\" width=\"100%\" fit=\"meet\"/>" +
        "<region id=\"Text\" top=\"80%\" left=\"0\" height=\"20%\" width=\"100%\" fit=\"scroll\"/>" +
        "</layout></head><body><par dur=\"8000ms\">" +
        "<img src=\"image.jpg\" region=\"Image\"/><text src=\"text.txt\" region=\"Text\"/>" +
        "</par></body></smil>"

    private class Part(val contentType: ByteArray, val id: String, val location: String, val data: ByteArray)

    fun sendRequest(toE164: String, text: String, jpeg: ByteArray, transactionId: String): ByteArray {
        val out = ByteArrayOutputStream()
        out.write(H_MESSAGE_TYPE); out.write(M_SEND_REQ)
        out.write(H_TRANSACTION_ID); textString(out, transactionId)
        out.write(H_MMS_VERSION); out.write(MMS_VERSION_1_2)
        out.write(H_FROM); out.write(1); out.write(INSERT_ADDRESS_TOKEN)
        out.write(H_TO); textString(out, "$toE164/TYPE=PLMN")
        out.write(H_MESSAGE_CLASS); out.write(CLASS_PERSONAL)
        out.write(H_DELIVERY_REPORT); out.write(NO)
        out.write(H_READ_REPORT); out.write(NO)

        val ct = ByteArrayOutputStream()
        ct.write(CT_MULTIPART_RELATED)
        ct.write(P_MR_START); textString(ct, "<smil>")
        ct.write(P_MR_TYPE); textString(ct, "application/smil")
        out.write(H_CONTENT_TYPE); valueLength(out, ct.size()); ct.writeTo(out)

        val parts = listOf(
            Part(contentType(textMediaType = "application/smil", name = "smil.xml"),
                "<smil>", "smil.xml", SMIL.toByteArray(Charsets.UTF_8)),
            Part(contentType(wellKnown = CT_IMAGE_JPEG, name = "image.jpg"),
                "<image>", "image.jpg", jpeg),
            Part(contentType(wellKnown = CT_TEXT_PLAIN, charset = CHARSET_UTF8, name = "text.txt"),
                "<text>", "text.txt", text.toByteArray(Charsets.UTF_8)),
        )
        uintvar(out, parts.size)
        for (p in parts) {
            val head = ByteArrayOutputStream()
            head.write(p.contentType)
            head.write(PH_CONTENT_ID); quotedString(head, p.id)
            head.write(PH_CONTENT_LOCATION); textString(head, p.location)
            uintvar(out, head.size())
            uintvar(out, p.data.size)
            head.writeTo(out)
            out.write(p.data)
        }
        return out.toByteArray()
    }

    private fun contentType(
        wellKnown: Int = -1, textMediaType: String = "", charset: Int = -1, name: String = ""
    ): ByteArray {
        val body = ByteArrayOutputStream()
        if (wellKnown >= 0) body.write(wellKnown) else textString(body, textMediaType)
        if (charset >= 0) { body.write(P_CHARSET); body.write(charset) }
        if (name.isNotEmpty()) { body.write(P_NAME); textString(body, name) }
        val out = ByteArrayOutputStream()
        valueLength(out, body.size())
        body.writeTo(out)
        return out.toByteArray()
    }

    fun textString(out: ByteArrayOutputStream, s: String) {
        val b = s.toByteArray(Charsets.UTF_8)
        if (b.isNotEmpty() && (b[0].toInt() and 0xFF) >= 0x80) out.write(0x7F)
        out.write(b)
        out.write(0)
    }

    fun quotedString(out: ByteArrayOutputStream, s: String) {
        out.write(0x22)
        out.write(s.toByteArray(Charsets.UTF_8))
        out.write(0)
    }

    fun valueLength(out: ByteArrayOutputStream, n: Int) {
        if (n <= 30) out.write(n) else { out.write(31); uintvar(out, n) }
    }

    fun uintvar(out: ByteArrayOutputStream, value: Int) {
        require(value >= 0)
        val bytes = ArrayList<Int>()
        var v = value
        bytes.add(v and 0x7F)
        v = v ushr 7
        while (v > 0) {
            bytes.add((v and 0x7F) or 0x80)
            v = v ushr 7
        }
        for (i in bytes.indices.reversed()) out.write(bytes[i])
    }
}
