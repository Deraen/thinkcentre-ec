// SPDX-License-Identifier: GPL-2.0-or-later
/*
 * thinkcentre_ec - fan/temperature monitoring and fan mode for Lenovo
 * ThinkCentre tiny desktops whose ACPI EC is a firmware stub.
 *
 * On the ThinkCentre M70q Gen 3 the ACPI EC device (H_EC) reports _STA = 0,
 * so no OS driver sees the fan. The firmware itself reads the embedded
 * controller through an LPC/eSPI memory window: EC RAM offset N is at
 * physical 0xFE0B0200 + N (\_SB.GERC). This driver reads that window with
 * byte loads, exactly like the AML does, and never writes to it.
 *
 * The fan mode is changed through the firmware's own "GamingWMI" method
 * (\WMI2.WMG0, method 5), which records the mode in GNVS (ICE4) and raises
 * an SMI that reprograms the EC fan curve.
 */

#define pr_fmt(fmt) KBUILD_MODNAME ": " fmt

#include <linux/acpi.h>
#include <linux/dmi.h>
#include <linux/hwmon.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/sysfs.h>
#include <linux/version.h>
#include <linux/wmi.h>

#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 15, 0)
#include <linux/platform_profile.h>
#define TC_HAVE_PLATFORM_PROFILE 1
#endif

#define TC_GAMEZONE_GUID	"887B54F3-DDDC-4B2C-8B88-68A26A8835D0"

#define TC_EC_WINDOW		0xFE0B0200
#define TC_EC_WINDOW_LEN	0x100

/* EC RAM offsets (M70q Gen 3, BIOS M43K, EC firmware M43C) */
#define TC_EC_FAN_HI		0x5C	/* fan tach, big-endian RPM */
#define TC_EC_FAN_LO		0x5D
#define TC_EC_PWM		0x76	/* fan PWM duty, 0..255 */
#define TC_EC_FW_ID		0xE8	/* ASCII EC firmware id, e.g. "M43CT17A" */

/* SetSmartFanMode / ICE4 values used by WMI2.WMG0 */
#define TC_WMI_SET_FAN_MODE	5
enum tc_fan_mode {
	TC_MODE_BALANCED	= 2,	/* ICE4 = 1, SMI 0x93 */
	TC_MODE_PERFORMANCE	= 3,	/* ICE4 = 0, SMI 0x94 */
	TC_MODE_FULL_SPEED	= 4,	/* ICE4 = 2, SMI 0x95 */
};

static bool force;
module_param(force, bool, 0444);
MODULE_PARM_DESC(force, "Skip the DMI and EC firmware id checks (dangerous)");

struct tc_temp {
	u8 off;
	bool frac;		/* followed by a 1/256 degC fraction byte */
	const char *label;
};

/* CPU temperature (EC 0x30) is left to coretemp. */
static const struct tc_temp tc_temps[] = {
	{ 0x24, true,  "VRM" },		/* SEN3 "eSIO VRM Sen" */
	{ 0x26, true,  "Ambient" },	/* SEN4 "eSIO AMB Sen" */
	{ 0x28, true,  "M.2" },		/* SEN5 "eSIO M2 Sen" */
	{ 0x32, false, "PCH" },		/* WMI1.WQD2 */
	{ 0x3C, true,  "EC 3C" },	/* unlabelled, follows load */
	{ 0x3E, true,  "EC 3E" },	/* unlabelled, steady */
};

struct tc_ec {
	struct wmi_device *wdev;
	void __iomem *win;
	struct mutex mode_lock;
	int mode;		/* last mode we know of, 0 if unknown */
};

/* --- EC window ----------------------------------------------------------- */

static u8 tc_rd(struct tc_ec *ec, u8 off)
{
	return readb(ec->win + off);
}

static int tc_read_rpm(struct tc_ec *ec)
{
	u8 hi, lo, hi2;
	int tries = 3;

	do {
		hi = tc_rd(ec, TC_EC_FAN_HI);
		lo = tc_rd(ec, TC_EC_FAN_LO);
		hi2 = tc_rd(ec, TC_EC_FAN_HI);
	} while (hi != hi2 && --tries);

	return (hi2 << 8) | lo;
}

static int tc_read_temp(struct tc_ec *ec, const struct tc_temp *t, long *val)
{
	u8 whole = tc_rd(ec, t->off);
	u8 frac = t->frac ? tc_rd(ec, t->off + 1) : 0;

	if (whole == 0x00 || whole == 0xFF)
		return -ENODATA;
	*val = whole * 1000L + (frac * 1000L) / 256;
	return 0;
}

/* --- hwmon --------------------------------------------------------------- */

static umode_t tc_hwmon_is_visible(const void *data, enum hwmon_sensor_types type,
				   u32 attr, int channel)
{
	return 0444;
}

static int tc_hwmon_read(struct device *dev, enum hwmon_sensor_types type,
			 u32 attr, int channel, long *val)
{
	struct tc_ec *ec = dev_get_drvdata(dev);

	switch (type) {
	case hwmon_fan:
		*val = tc_read_rpm(ec);
		return 0;
	case hwmon_pwm:
		*val = tc_rd(ec, TC_EC_PWM);
		return 0;
	case hwmon_temp:
		return tc_read_temp(ec, &tc_temps[channel], val);
	default:
		return -EOPNOTSUPP;
	}
}

static int tc_hwmon_read_string(struct device *dev, enum hwmon_sensor_types type,
				u32 attr, int channel, const char **str)
{
	if (type != hwmon_temp)
		return -EOPNOTSUPP;
	*str = tc_temps[channel].label;
	return 0;
}

static const struct hwmon_channel_info * const tc_hwmon_info[] = {
	HWMON_CHANNEL_INFO(fan, HWMON_F_INPUT),
	HWMON_CHANNEL_INFO(pwm, HWMON_PWM_INPUT),
	HWMON_CHANNEL_INFO(temp,
			   HWMON_T_INPUT | HWMON_T_LABEL,
			   HWMON_T_INPUT | HWMON_T_LABEL,
			   HWMON_T_INPUT | HWMON_T_LABEL,
			   HWMON_T_INPUT | HWMON_T_LABEL,
			   HWMON_T_INPUT | HWMON_T_LABEL,
			   HWMON_T_INPUT | HWMON_T_LABEL),
	NULL
};

static_assert(ARRAY_SIZE(tc_temps) == 6);

static const struct hwmon_ops tc_hwmon_ops = {
	.is_visible = tc_hwmon_is_visible,
	.read = tc_hwmon_read,
	.read_string = tc_hwmon_read_string,
};

static const struct hwmon_chip_info tc_hwmon_chip = {
	.ops = &tc_hwmon_ops,
	.info = tc_hwmon_info,
};

/* --- fan mode ------------------------------------------------------------ */

/*
 * WMG0 method 6 (GetSmartFanMode) returns without releasing its mutex, so
 * read the GNVS field it is based on instead.
 */
static int tc_get_mode(struct tc_ec *ec)
{
	unsigned long long ice4;
	acpi_status status;

	status = acpi_evaluate_integer(NULL, "\\ICE4", NULL, &ice4);
	if (ACPI_FAILURE(status))
		return ec->mode ? ec->mode : -EIO;

	switch (ice4) {
	case 0: return TC_MODE_PERFORMANCE;
	case 1: return TC_MODE_BALANCED;
	case 2: return TC_MODE_FULL_SPEED;
	default: return -EIO;
	}
}

static int tc_set_mode(struct tc_ec *ec, int mode)
{
	u32 arg = mode;
	struct acpi_buffer in = { sizeof(arg), &arg };
	acpi_status status;

	if (mode != TC_MODE_BALANCED && mode != TC_MODE_PERFORMANCE &&
	    mode != TC_MODE_FULL_SPEED)
		return -EINVAL;

	mutex_lock(&ec->mode_lock);
	status = wmidev_evaluate_method(ec->wdev, 0, TC_WMI_SET_FAN_MODE, &in, NULL);
	if (ACPI_SUCCESS(status))
		ec->mode = mode;
	mutex_unlock(&ec->mode_lock);

	return ACPI_SUCCESS(status) ? 0 : -EIO;
}

static const char * const tc_mode_names[] = {
	[TC_MODE_BALANCED]	= "balanced",
	[TC_MODE_PERFORMANCE]	= "performance",
	[TC_MODE_FULL_SPEED]	= "full-speed",
};

static ssize_t fan_mode_show(struct device *dev, struct device_attribute *attr,
			     char *buf)
{
	struct tc_ec *ec = dev_get_drvdata(dev);
	int mode = tc_get_mode(ec);
	int i, len = 0;

	if (mode < 0)
		return mode;
	for (i = TC_MODE_BALANCED; i <= TC_MODE_FULL_SPEED; i++)
		len += sysfs_emit_at(buf, len, i == mode ? "[%s] " : "%s ",
				     tc_mode_names[i]);
	buf[len - 1] = '\n';
	return len;
}

static ssize_t fan_mode_store(struct device *dev, struct device_attribute *attr,
			      const char *buf, size_t count)
{
	struct tc_ec *ec = dev_get_drvdata(dev);
	int i, ret;

	for (i = TC_MODE_BALANCED; i <= TC_MODE_FULL_SPEED; i++) {
		if (sysfs_streq(buf, tc_mode_names[i]))
			break;
	}
	if (i > TC_MODE_FULL_SPEED)
		return -EINVAL;

	ret = tc_set_mode(ec, i);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(fan_mode);

static ssize_t ec_firmware_show(struct device *dev, struct device_attribute *attr,
				char *buf)
{
	struct tc_ec *ec = dev_get_drvdata(dev);
	char id[9];
	int i;

	for (i = 0; i < 8; i++) {
		u8 c = tc_rd(ec, TC_EC_FW_ID + i);

		id[i] = (c >= 0x20 && c < 0x7f) ? c : '?';
	}
	id[8] = '\0';
	return sysfs_emit(buf, "%s\n", id);
}
static DEVICE_ATTR_RO(ec_firmware);

static struct attribute *tc_attrs[] = {
	&dev_attr_fan_mode.attr,
	&dev_attr_ec_firmware.attr,
	NULL
};
ATTRIBUTE_GROUPS(tc);

#ifdef TC_HAVE_PLATFORM_PROFILE
static int tc_pp_probe(void *drvdata, unsigned long *choices)
{
	set_bit(PLATFORM_PROFILE_BALANCED, choices);
	set_bit(PLATFORM_PROFILE_PERFORMANCE, choices);
	set_bit(PLATFORM_PROFILE_MAX_POWER, choices);
	return 0;
}

static int tc_pp_get(struct device *dev, enum platform_profile_option *profile)
{
	struct tc_ec *ec = dev_get_drvdata(dev);
	int mode = tc_get_mode(ec);

	switch (mode) {
	case TC_MODE_BALANCED:
		*profile = PLATFORM_PROFILE_BALANCED;
		return 0;
	case TC_MODE_PERFORMANCE:
		*profile = PLATFORM_PROFILE_PERFORMANCE;
		return 0;
	case TC_MODE_FULL_SPEED:
		*profile = PLATFORM_PROFILE_MAX_POWER;
		return 0;
	default:
		return mode < 0 ? mode : -EIO;
	}
}

static int tc_pp_set(struct device *dev, enum platform_profile_option profile)
{
	struct tc_ec *ec = dev_get_drvdata(dev);

	switch (profile) {
	case PLATFORM_PROFILE_BALANCED:
		return tc_set_mode(ec, TC_MODE_BALANCED);
	case PLATFORM_PROFILE_PERFORMANCE:
		return tc_set_mode(ec, TC_MODE_PERFORMANCE);
	case PLATFORM_PROFILE_MAX_POWER:
		return tc_set_mode(ec, TC_MODE_FULL_SPEED);
	default:
		return -EOPNOTSUPP;
	}
}

static const struct platform_profile_ops tc_pp_ops = {
	.probe = tc_pp_probe,
	.profile_get = tc_pp_get,
	.profile_set = tc_pp_set,
};
#endif

/* --- probe --------------------------------------------------------------- */

static const struct dmi_system_id tc_dmi_table[] = {
	{
		.ident = "ThinkCentre M70q Gen 3",
		.matches = {
			DMI_MATCH(DMI_SYS_VENDOR, "LENOVO"),
			DMI_MATCH(DMI_PRODUCT_VERSION, "ThinkCentre M70q Gen 3"),
		},
	},
	{
		.ident = "ThinkCentre M70q Gen 3 (board 330B)",
		.matches = {
			DMI_MATCH(DMI_BOARD_VENDOR, "LENOVO"),
			DMI_EXACT_MATCH(DMI_BOARD_NAME, "330B"),
		},
	},
	{ }
};

static int tc_probe(struct wmi_device *wdev, const void *context)
{
	struct device *dev = &wdev->dev;
	struct device *hwmon;
	struct tc_ec *ec;
	int ret;

	if (!dmi_check_system(tc_dmi_table) && !force)
		return -ENODEV;

	ec = devm_kzalloc(dev, sizeof(*ec), GFP_KERNEL);
	if (!ec)
		return -ENOMEM;
	ec->wdev = wdev;
	ret = devm_mutex_init(dev, &ec->mode_lock);
	if (ret)
		return ret;

	/*
	 * Not request_mem_region(): the firmware's AML maps the same window,
	 * and it is shared with the EC, not owned by us.
	 */
	ec->win = devm_ioremap(dev, TC_EC_WINDOW, TC_EC_WINDOW_LEN);
	if (!ec->win)
		return -ENOMEM;

	/* Sanity check that the window really is this EC: firmware id "M43C". */
	if (tc_rd(ec, TC_EC_FW_ID) != 'M' || tc_rd(ec, TC_EC_FW_ID + 1) != '4' ||
	    tc_rd(ec, TC_EC_FW_ID + 2) != '3' || tc_rd(ec, TC_EC_FW_ID + 3) != 'C') {
		if (!force) {
			dev_info(dev, "unexpected EC firmware id at 0x%x, not binding\n",
				 TC_EC_WINDOW + TC_EC_FW_ID);
			return -ENODEV;
		}
		dev_warn(dev, "unexpected EC firmware id, continuing (force=1)\n");
	}

	dev_set_drvdata(dev, ec);
	ret = tc_get_mode(ec);
	ec->mode = ret > 0 ? ret : 0;

	hwmon = devm_hwmon_device_register_with_info(dev, "thinkcentre_ec", ec,
						     &tc_hwmon_chip, NULL);
	if (IS_ERR(hwmon))
		return PTR_ERR(hwmon);

#ifdef TC_HAVE_PLATFORM_PROFILE
	{
		struct device *pp;

		pp = devm_platform_profile_register(dev, "thinkcentre-ec", ec, &tc_pp_ops);
		if (IS_ERR(pp))
			dev_warn(dev, "platform_profile not registered: %pe\n", pp);
	}
#endif
	return 0;
}

static const struct wmi_device_id tc_wmi_ids[] = {
	{ .guid_string = TC_GAMEZONE_GUID },
	{ }
};
MODULE_DEVICE_TABLE(wmi, tc_wmi_ids);

static struct wmi_driver tc_driver = {
	.driver = {
		.name = "thinkcentre_ec",
		.dev_groups = tc_groups,
	},
	.id_table = tc_wmi_ids,
	.probe = tc_probe,
};
module_wmi_driver(tc_driver);

MODULE_AUTHOR("Juho Teperi <juho.teperi@iki.fi>");
MODULE_DESCRIPTION("Lenovo ThinkCentre M70q Gen 3 EC fan/temperature monitor and fan mode");
MODULE_LICENSE("GPL");
