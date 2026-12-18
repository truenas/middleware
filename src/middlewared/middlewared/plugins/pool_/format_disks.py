from middlewared.service import Service, private


class PoolService(Service):

    @private
    async def format_disks(self, job, disks, base_percentage=0, upper_percentage=100):
        """
        Format all disks, putting all ZFS partitions created into their respective vdevs.
        """
        await self.call2(self.s.zpool.format_disks, job, disks, base_percentage, upper_percentage)
